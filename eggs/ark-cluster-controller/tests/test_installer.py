import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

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

    def test_release_notes_have_absolute_links(self):
        self.assertTrue(build_egg.notes())  # the current version has a changelog section
        with tempfile.TemporaryDirectory() as folder, patch.object(build_egg, "HERE", pathlib.Path(folder)), \
                patch.object(build_egg, "version", lambda: "v1.2.0"):
            changelog = pathlib.Path(folder) / "CHANGELOG.md"
            changelog.write_text("# Changelog\n\n## 1.2.0 (new)\n- See [web](docs/WEB.md), [x](https://example.invalid)\n\n## 1.1.0\n- old\n")
            notes = build_egg.notes()
            self.assertIn(f"/blob/{build_egg.TAG_PREFIX}v1.2.0/eggs/", notes)
            self.assertIn("(https://example.invalid)", notes)
            self.assertNotIn("](docs/", notes)
            self.assertNotIn("old", notes)
            changelog.write_text("# Changelog\n\n## 1.1.0\n- old\n")
            with self.assertRaises(SystemExit):
                build_egg.notes()

    def test_every_local_import_is_bundled(self):
        local = {path.stem for path in build_egg.HERE.glob("*.py")}
        for name in build_egg.MODULES:
            source = (build_egg.HERE / name).read_text(encoding="utf-8")
            for module in re.findall(r"^\s*(?:from|import)\s+([a-z_]+)", source, re.MULTILINE):
                if module in local:
                    self.assertIn(module + ".py", build_egg.MODULES)

    def test_egg_variable_matches_script_default(self):
        egg = build_egg.build()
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
        self.script = build_egg.build()["scripts"]["installation"]["script"].replace("/mnt/server", str(self.server))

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
        self.assertEqual(self.names(), {*build_egg.MODULES, "controller.json", ".pteroignore"})
        for name in build_egg.MODULES:
            self.assertEqual((self.server / name).read_bytes(), (build_egg.HERE / name).read_text(encoding="utf-8").encode())
        self.assertFalse(json.loads((self.server / "controller.json").read_text())["enabled"])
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
        backups = list(self.server.glob("*.bak"))
        self.assertEqual([path.read_text() for path in backups], ["old"])  # unchanged modules need no backup
        self.assertEqual(len((self.server / ".pteroignore").read_text().split()), 5)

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
