import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import paths
import build_egg

FAKE_CURL = """#!/bin/sh
# Serve release files from a directory; record the requested address.
while [ $# -gt 1 ]; do
    if [ "$1" = "-o" ]; then out=$2; fi
    shift
done
echo "$1" >> "$FAKE_LOG"
cp "$FAKE_RELEASE/$(basename "$1")" "$out"
"""


class BundleTests(unittest.TestCase):
    def test_bundle_is_reproducible_and_complete(self):
        raw = build_egg.bundle()
        self.assertEqual(raw, build_egg.bundle())
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            files = {member.name: tar.extractfile(member).read() for member in tar}
        self.assertEqual(files["MODULES"].decode().split(), list(build_egg.MODULES))
        self.assertEqual(files["VERSION"].decode().strip(), build_egg.version())
        self.assertIn(b"GNU GENERAL PUBLIC LICENSE", files["LICENSE"])
        for name in (*build_egg.MODULES, "controller.example.json", "install.sh"):
            self.assertEqual(files[name], (build_egg.HERE / name).read_text(encoding="utf-8").encode())
        shipped = {path.relative_to(build_egg.HERE).as_posix() for path in paths.APP.rglob("*")
                   if path.is_file() and "__pycache__" not in path.parts}
        self.assertEqual(shipped, {name for name in build_egg.MODULES if name.startswith("app/")})

    def test_release_tag_decides_the_version(self):
        tag = build_egg.tag_version(build_egg.TAG_PREFIX + "v1.2.3-rc.4")
        self.assertEqual(tag, "v1.2.3-rc.4")
        with tarfile.open(fileobj=io.BytesIO(build_egg.bundle(tag))) as tar:
            self.assertEqual(tar.extractfile("VERSION").read(), b"v1.2.3-rc.4\n")
            self.assertEqual(tar.extractfile(build_egg.VERSION_FILE).read().count(b'\nCONTROLLER_VERSION = "1.2.3-rc.4"\n'), 1)
        self.assertEqual(build_egg.build(tag)["variables"][0]["default_value"], tag)
        self.assertTrue(build_egg.version().endswith("-dev"))
        for bad in ("v1.2.3", "other-egg-v1.2.3", *(build_egg.TAG_PREFIX + x for x in ("1.2.3", "v1.2", "v1.2.3-dev", "v1.2.3-beta", ""))):
            with self.subTest(bad), self.assertRaises(SystemExit):
                build_egg.tag_version(bad)

    def test_release_notes_have_absolute_links(self):
        self.assertTrue(build_egg.notes("v0.5.0"))
        with tempfile.TemporaryDirectory() as folder, patch.object(build_egg, "HERE", pathlib.Path(folder)):
            changelog = pathlib.Path(folder) / "CHANGELOG.md"
            changelog.write_text("# Changelog\n\n## 1.2.0 (new)\n- See [web](docs/WEB.md), [x](https://example.invalid)\n\n## 1.1.0\n- old\n")
            notes = build_egg.notes("v1.2.0")
            self.assertIn(f"/blob/{build_egg.TAG_PREFIX}v1.2.0/eggs/", notes)
            self.assertIn("(https://example.invalid)", notes)
            self.assertNotIn("](docs/", notes)
            self.assertNotIn("old", notes)
            self.assertEqual(build_egg.notes("v1.1.0-rc.2"), "- old")  # a candidate uses the section of its version
            changelog.write_text("# Changelog\n\n## 1.1.0\n- old\n")
            with self.assertRaises(SystemExit):
                build_egg.notes("v1.2.0")
            changelog.write_text("# Changelog\n\n## Unreleased\n- next\n\n## 1.1.0\n- old\n")
            self.assertEqual(build_egg.notes("v1.2.0-rc.1"), "- next")

    def test_every_local_import_is_bundled(self):
        local = {path.stem for path in (*build_egg.HERE.glob("*.py"), *paths.APP.glob("*.py"))}
        bundled = {pathlib.PurePath(name).name for name in build_egg.MODULES}
        for name in build_egg.MODULES:
            if not name.endswith(".py"):
                continue
            source = (build_egg.HERE / name).read_text(encoding="utf-8")
            for module in re.findall(r"^\s*(?:from|import)\s+([a-z_]+)", source, re.MULTILINE):
                if module in local:
                    self.assertIn(module + ".py", bundled)

    def test_egg_variable_matches_script_default(self):
        # The egg in the repository must work before the next release exists.
        self.assertEqual(build_egg.build()["variables"][0]["default_value"], "latest")
        egg = build_egg.build("v1.2.3")
        variable, = egg["variables"]
        script = egg["scripts"]["installation"]["script"]
        self.assertEqual(variable["env_variable"], "VERSION")
        self.assertIn('VERSION="${VERSION:-%s}"' % variable["default_value"], script)
        self.assertNotIn("@", script)


@unittest.skipUnless(os.name == "posix" and all(shutil.which(x) for x in ("sh", "tar", "sha256sum", "cmp", "jq")), "POSIX tools")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.server, self.release, tools = (self.root / name for name in ("server", "release", "tools"))
        for path in (self.server, self.release, tools):
            path.mkdir()
        self.publish(build_egg.bundle())
        curl = tools / "curl"
        curl.write_text(FAKE_CURL)
        curl.chmod(0o755)
        self.log = self.root / "log"
        self.env = {"PATH": f"{tools}:{os.environ['PATH']}", "FAKE_LOG": str(self.log), "FAKE_RELEASE": str(self.release)}
        self.script = build_egg.build(build_egg.version())["scripts"]["installation"]["script"].replace("/mnt/server", str(self.server))

    def publish(self, raw, digest=None):
        (self.release / build_egg.BUNDLE).write_bytes(raw)
        digest = digest or hashlib.sha256(raw).hexdigest()
        (self.release / (build_egg.BUNDLE + ".sha256")).write_text(f"{digest}  {build_egg.BUNDLE}\n")

    def install(self, version=None):
        env = {**self.env, **({"VERSION": version} if version is not None else {})}
        return subprocess.run(["sh"], input=self.script.encode(), env=env, cwd=self.root, capture_output=True, timeout=30)

    def releases(self, *items):
        data = [{"tag_name": tag, "draft": False, "prerelease": pre, "assets": [{"name": name} for name in assets]}
                for tag, pre, assets in items]
        (self.release / "releases?per_page=100").write_text(json.dumps(data))

    def test_latest_selects_newest_stable_release_of_this_egg(self):
        files, mine = [build_egg.BUNDLE], build_egg.TAG_PREFIX
        self.releases(("other-egg-v9.0.0", False, files), (mine + "v0.11.0-rc.1", True, files),
                      (mine + "v0.12.0", False, []),  # files not published yet
                      (mine + "v0.9.0", False, files), (mine + "v0.10.0", False, files), ("v0.4.0", False, files))
        self.assertEqual(self.install("latest").returncode, 0)
        self.assertIn(f"/releases/download/{mine}v0.10.0/", self.log.read_text().splitlines()[-1])

    def test_latest_without_stable_release_changes_nothing(self):
        self.releases(("other-egg-v9.0.0", False, [build_egg.BUNDLE]))
        result = self.install("latest")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"no stable release found", result.stdout)
        self.assertEqual(self.names(), set())

    def names(self):
        return {path.name for path in self.server.iterdir()}

    def test_fresh_install(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.names(), {"app", "config", "controller.py", "ark_setup.py", ".pteroignore"})
        for name in build_egg.MODULES:
            self.assertEqual((self.server / name).read_bytes(), (build_egg.HERE / name).read_text(encoding="utf-8").encode())
        self.assertFalse(json.loads((self.server / "config/controller.json").read_text())["enabled"])
        self.assertIn(f"/releases/download/ark-cluster-controller-{build_egg.version()}/", self.log.read_text())

    def test_update_preserves_state_and_backs_up_changes(self):
        self.install()
        for name, text in (("controller.json", "custom"), ("scheduler-state.json", "journal"), ("webui.json", "web"),
                           ("webui.key", "k"), ("api.key", "k"), ("rcon.island.key", "k"), ("controller.py", "old")):
            (self.server / name).write_text(text)
        self.assertEqual(self.install().returncode, 0)
        for name, text in (("controller.json", "custom"), ("scheduler-state.json", "journal"), ("webui.json", "web")):
            self.assertEqual((self.server / name).read_text(), text)
        for name in ("webui.key", "api.key", "rcon.island.key"):
            self.assertEqual((self.server / name).stat().st_mode & 0o777, 0o600)
        backup, = self.server.glob("*.bak")
        self.assertEqual((backup / "controller.py").read_text(), "old")
        self.assertTrue((backup / "app/ark_controller.py").is_file())
        self.install()
        self.assertEqual(list(self.server.glob("*.bak")), [backup])  # nothing changed, so no new backup
        self.assertEqual(len((self.server / ".pteroignore").read_text().split()), 6)

    def flat_installation(self):
        """Files of a version up to 0.5, which had all modules in the server root."""
        old = {name: f"old {name}" for name in ("controller.py", "ark_setup.py", "ark_integrations.py", "ark_maintenance.py",
               "ark_save_verification.py", "ark_updates.py", "ark_web.py", "ark_web_assets.py")}
        for name, text in {**old, "controller.json": "custom", "api.key": "k"}.items():
            (self.server / name).write_text(text)
        return old

    def test_upgrade_from_flat_layout(self):
        old = self.flat_installation()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        backup, = self.server.glob("*.bak")
        self.assertEqual({path.name: path.read_text() for path in backup.iterdir()}, old)
        self.assertEqual(self.names(), {"app", "controller.py", "ark_setup.py", "controller.json", "api.key", ".pteroignore", backup.name})
        self.assertEqual((self.server / "controller.json").read_text(), "custom")
        # The start files find the program and use the server root for configuration.
        (self.server / "controller.json").unlink()
        started = subprocess.run([sys.executable, "-B", self.server / "controller.py"], capture_output=True, timeout=30, cwd=self.root)
        self.assertIn(b"controller.json is missing", started.stderr)
        setup = subprocess.run([sys.executable, "-B", self.server / "ark_setup.py"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        self.assertIn(b"Run this in a terminal", setup.stderr)
        shutil.rmtree(self.server / "app")
        broken = subprocess.run([sys.executable, "-B", self.server / "controller.py"], capture_output=True, timeout=30)
        self.assertIn(b"app folder is missing", broken.stderr)
        self.assertNotIn(b"Traceback", broken.stderr)

    def test_failed_replacement_restores_previous_version(self):
        real = shutil.which("mv")
        fake = self.root / "tools/mv"
        def contents():
            return {path.relative_to(self.server).as_posix(): path.read_bytes() for path in self.server.rglob("*")
                    if path.is_file() and ".bak" not in str(path)}
        for layout in ("flat", "app"):
            # Fail while moving the app folder, a start file and an old module.
            for target in ("app", "ark_setup.py", *(["pre-install.*"] if layout == "flat" else [])):
                with self.subTest(layout=layout, target=target):
                    shutil.rmtree(self.server)
                    self.server.mkdir()
                    fake.unlink(missing_ok=True)
                    if layout == "flat":
                        self.flat_installation()
                    else:
                        self.install()
                        (self.server / "app/ark_web.py").write_text("previous")
                    before = contents()
                    fake.write_text(f"""#!/bin/sh
for last; do :; done
case "$*" in *.controller-new*|ark_web.py*) case "$last" in {target}) exit 1 ;; esac ;; esac
exec {real} "$@"
""")
                    fake.chmod(0o755)
                    result = self.install()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"previous version was restored", result.stdout)
                    self.assertEqual(contents(), before)
                    self.assertFalse((self.server / ".controller-new").exists())

    def test_failures_leave_installation_untouched(self):
        self.install()
        (self.server / "controller.py").write_text("working")
        before = self.names()
        self.publish(build_egg.bundle(), digest="0" * 64)
        self.assertIn(b"checksum mismatch", self.install().stdout)
        (self.release / build_egg.BUNDLE).unlink()
        failed = self.install()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"download failed", failed.stdout)
        self.assertEqual((self.server / "controller.py").read_text(), "working")
        self.assertEqual(self.names(), before)

    def test_invalid_versions_never_download(self):
        for version in ("main", "v1/../../x", "v1 x", "$(id)", "../v1", "-v1", "v"):
            with self.subTest(version):
                result = self.install(version)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Invalid VERSION", result.stdout)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
