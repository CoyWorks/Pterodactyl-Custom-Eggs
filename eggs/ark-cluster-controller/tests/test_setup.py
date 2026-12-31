import copy
import io
import json
import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import paths
import ark_setup
from ark_paths import FOLDERS, adopt, locate, make_folders, restore
from ark_setup import Wizard, ensure_web_key, prepare_files, protect_keys, run_check
from ark_web import load_settings
from test_controller import CONFIG as BASE, FakeApi, module

CONFIG = {**copy.deepcopy(BASE), "panel_url": "https://panel.example.com"}
HOOK = "https://discord.com/api/webhooks/123/SECRET-token"
EXAMPLE = json.loads((paths.EGG / "controller.example.json").read_text())


class PanelApi(FakeApi):
    def __init__(self):
        super().__init__()
        self.granted = ["control.start", "control.stop"]
        self.players = b"No Players Connected"

    def permissions(self, sid):
        return self.granted

    def list_players(self, name, spec, *, timeout):
        if isinstance(self.players, Exception):
            raise self.players
        return self.players

    def servers(self):
        return [{"identifier": "01234567", "uuid": "a", "name": "ARK - The Island!", "addresses": ["203.0.113.5", "10.0.0.5"]},
                {"identifier": "89abcdef", "uuid": "b", "name": "Ragnarok", "addresses": []},
                {"identifier": "ffffffff", "uuid": "me", "name": "Controller", "addresses": []}]


class SetupCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.said = []
        self.api = PanelApi()
        self.api.root = self.root / "secrets"
        make_folders(self.root)

    def mode(self, name):
        return locate(self.root, name).stat().st_mode & 0o777

    def text(self):
        return "\n".join(self.said)


class LayoutTests(SetupCase):
    OLD = {"controller.json": '{"panel_url": "https://panel.example.com"}', "controller.json.previous": "previous", "webui.json": "web",
           "api.key": "A", "rcon.island.key": "R", "discord.ops.key": "D", "webui.key": "W", "backup.key": "B",
           "scheduler-state.json": "{}", ".shutdown-incomplete": "", ".update-prepared": ""}

    def setUp(self):
        super().setUp()
        for folder in FOLDERS:
            (self.root / folder).rmdir()

    def files(self):
        return {p.relative_to(self.root).as_posix(): p.read_text() for p in self.root.rglob("*") if p.is_file()}

    def write(self, **files):
        for name, text in files.items():
            (self.root / name).write_text(text)

    def test_move_and_rollback_keep_every_file(self):
        self.write(**self.OLD, **{"notes.txt": "mine", "controller.py": "code"})
        os.utime(self.root / ".update-prepared", (1000, 1000))
        before = self.files()
        self.assertTrue(adopt(self.root, self.said.append))
        self.assertEqual({p.name for p in self.root.iterdir()}, {*FOLDERS, "notes.txt", "controller.py"})
        self.assertEqual({name: locate(self.root, name).read_text() for name in self.OLD}, self.OLD)
        self.assertEqual(locate(self.root, ".update-prepared").stat().st_mtime, 1000)  # its age decides about autostart
        for folder, mode in FOLDERS.items():
            self.assertEqual((self.root / folder).stat().st_mode & 0o777, mode)
        self.assertFalse(adopt(self.root, self.said.append))  # repeating changes nothing
        restore(self.root, self.said.append)
        self.assertEqual(self.files(), before)
        self.assertTrue(adopt(self.root, self.said.append))

    def test_interrupted_move_is_completed(self):
        self.write(**self.OLD)
        real, calls = os.replace, []
        def failing(source, target):
            calls.append(source)
            if len(calls) == 4:
                raise OSError("disk")
            real(source, target)
        with patch("ark_paths.os.replace", failing), self.assertRaises(OSError):
            adopt(self.root, self.said.append)
        adopt(self.root, self.said.append)
        self.assertEqual({name: locate(self.root, name).read_text() for name in self.OLD}, self.OLD)

    def test_conflicts_move_nothing_and_show_no_contents(self):
        make_folders(self.root)
        self.write(**self.OLD)
        locate(self.root, "api.key").write_text("OTHER-SECRET")
        before = self.files()
        with self.assertRaises(ValueError) as caught:
            adopt(self.root, self.said.append)
        self.assertIn("api.key and secrets/api.key", str(caught.exception))
        self.assertNotIn("SECRET", str(caught.exception))
        self.assertEqual(self.files(), before)

    def test_harmless_duplicates_are_resolved(self):
        make_folders(self.root)
        example = json.dumps(EXAMPLE)
        self.write(**{"controller.json": example, "api.key": "\n", "rcon.island.key": "filled", "webui.key": "same", "scheduler-state.json": "old"})
        os.utime(self.root / "scheduler-state.json", (1000, 1000))
        for name, text in (("controller.json", "mine"), ("api.key", "A"), ("rcon.island.key", ""), ("webui.key", "same"), ("scheduler-state.json", "new")):
            locate(self.root, name).write_text(text)
        adopt(self.root, self.said.append)
        self.assertEqual(self.files(), {"config/controller.json": "mine", "config/controller.json.example": example, "secrets/api.key": "A",
                                        "secrets/rcon.island.key": "filled", "secrets/webui.key": "same",
                                        "data/scheduler-state.json": "new", "data/scheduler-state.json.older": "old"})

    def test_links_are_refused(self):
        with tempfile.TemporaryDirectory() as outside:
            (self.root / "api.key").symlink_to(pathlib.Path(outside) / "x")
            with self.assertRaises(ValueError):
                adopt(self.root, self.said.append)
            (self.root / "api.key").unlink()
            (self.root / "secrets").rmdir()
            (self.root / "secrets").symlink_to(outside)
            with self.assertRaises(ValueError):
                adopt(self.root, self.said.append)


class FileTests(SetupCase):
    def test_setup_creates_private_empty_files_and_lists_them(self):
        config = {**copy.deepcopy(CONFIG), "discord": {"enabled": True, "destinations": {"ops": ["*"]}}}
        config["servers"]["ragnarok"]["enabled"] = False
        locate(self.root, "rcon.island.key").write_text("filled")
        locate(self.root, "rcon.island.key").chmod(0o644)
        prepare_files(config, self.root, self.said.append)
        self.assertEqual({p.name for p in (self.root / "secrets").iterdir()}, {"api.key", "rcon.island.key", "discord.ops.key"})
        for name in ("api.key", "rcon.island.key", "discord.ops.key"):
            self.assertEqual(self.mode(name), 0o600)
        self.assertEqual(locate(self.root, "rcon.island.key").read_text(), "filled")
        self.assertIn("discord.ops.key: Discord webhook", self.text())
        self.assertNotIn("rcon.island.key:", self.text())

    def test_example_configuration_gets_directions_only(self):
        prepare_files(EXAMPLE, self.root, self.said.append)
        self.assertEqual([p for p in self.root.rglob("*") if p.is_file()], [])
        self.assertIn("first set panel_url", self.text())

    def test_web_key_is_generated_once_and_never_shown(self):
        self.assertFalse(ensure_web_key(self.root))
        locate(self.root, "webui.json").write_text('{"enabled": true}')
        prepare_files(copy.deepcopy(CONFIG), self.root, self.said.append)
        key = locate(self.root, "webui.key").read_text().strip()
        self.assertNotIn(key, self.text())
        self.assertEqual(self.mode("webui.key"), 0o600)
        self.assertIsNotNone(load_settings(self.root))
        self.assertFalse(ensure_web_key(self.root))
        self.assertEqual(locate(self.root, "webui.key").read_text().strip(), key)

    @unittest.skipUnless(os.name == "posix", "POSIX")
    def test_symlinks_are_not_followed(self):
        target = self.root / "other"
        target.write_text("")
        target.chmod(0o644)
        locate(self.root, "webui.json").write_text('{"enabled": true}')
        for name in ("webui.key", "api.key"):
            locate(self.root, name).symlink_to(target)
        protect_keys(self.root)
        self.assertFalse(ensure_web_key(self.root))
        prepare_files(copy.deepcopy(CONFIG), self.root, self.said.append)
        self.assertEqual((target.read_text(), target.stat().st_mode & 0o777), ("", 0o644))


class CheckTests(SetupCase):
    def check(self, *, probe=lambda *_: None, **changes):
        config = {**copy.deepcopy(CONFIG), "players": {"enabled": True}, **changes}
        for number, spec in enumerate(config["servers"].values()):
            spec.update(rcon_host="10.0.0.5", rcon_port=27020 + number)
        ctl = module.Controller(config, self.api, rcon=self.api, log=self.said.append)
        self.said.clear()
        return run_check(ctl, self.root, self.said.append, probe=probe, load_web=load_settings)

    def test_healthy_setup_passes_without_side_effects(self):
        locate(self.root, "api.key").write_text("token")
        self.assertTrue(self.check(), self.text())
        self.assertIn("RCON works; 0 player(s)", self.text())
        self.assertEqual(self.api.events, [])

    def test_stale_world_and_backup_bridge(self):
        locate(self.root, "api.key").write_text("token")
        servers = copy.deepcopy(CONFIG["servers"])
        for spec in servers.values():
            spec["save_verification"] = {"enabled": True, "method": "pterodactyl", "file": "Saved/World.ark"}
        self.api.granted.append("file.read")
        self.api.list_files = lambda sid, folder: {"data": [{"attributes": {
            "name": "World.ark", "modified_at": "2020-01-01T00:00:00+00:00" if sid == "01234567" else "2999-01-01T00:00:00+00:00"}}]}
        self.assertFalse(self.check(servers=servers, backup={"enabled": True, "policy": "off", "spool_path": str(self.root / "none")}))
        self.assertIn("[WARN] island: the map runs, but its world file is", self.text())
        self.assertNotIn("[WARN] ragnarok: the map runs", self.text())
        self.assertIn("[FAIL] backup bridge does not answer", self.text())
        ctl = SimpleNamespace(config={}, backup=SimpleNamespace(request=lambda *_, **__: {"watcher_scopes": [
            {"map": "island", "available": False}, {"map": None, "available": True, "latest": None}, {"map": "x", "available": True, "latest": "a", "invalid_count": 2}]}))
        self.assertEqual([level for level, _ in ark_setup.check_backup(ctl)], ["OK", "FAIL", "WARN", "WARN"])

    def test_crash_restart_needs_the_activity_log(self):
        locate(self.root, "api.key").write_text("token")
        servers = copy.deepcopy(CONFIG["servers"])
        servers["island"]["crash_restart"] = "on"
        self.assertFalse(self.check(servers=servers, health={"enabled": True}))
        self.assertIn("[FAIL] island: missing permission(s): activity.read", self.text())
        self.assertNotIn("[FAIL] ragnarok: missing", self.text())

    def test_missing_key_and_example(self):
        self.assertFalse(self.check())
        self.assertIn("api.key is missing or empty", self.text())
        ctl = module.Controller(copy.deepcopy(EXAMPLE), self.api, log=self.said.append)
        self.assertFalse(run_check(ctl, self.root, self.said.append, probe=None))

    def test_problems_are_named_per_map(self):
        locate(self.root, "api.key").write_text("token")
        self.api.granted = ["control.start", "control.console"]
        self.api.players = RuntimeError("RCON authentication rejected")
        self.api.states["89abcdef"] = "offline"
        def probe(*_):
            raise OSError
        self.assertFalse(self.check(probe=probe, health={"enabled": True}))
        for expected in ("[FAIL] island: missing permission(s): control.stop", "Console permission is not needed",
                         "[FAIL] island: RCON failed: RCON authentication rejected", "query_host and query_port are not set",
                         "[FAIL] ragnarok: secrets/rcon.ragnarok.key is missing"):
            self.assertIn(expected, self.text())

    def test_api_errors_have_a_hint_and_owner_is_flagged(self):
        locate(self.root, "api.key").write_text("token")
        self.api.granted = ["*"]
        self.assertTrue(self.check())
        self.assertIn("use a dedicated subuser", self.text())
        self.api.state = lambda sid: (_ for _ in ()).throw(RuntimeError("API HTTP 401: resources"))
        self.assertFalse(self.check())
        self.assertIn("invalid or revoked", self.text())

    def test_bad_secrets_are_not_displayed(self):
        locate(self.root, "api.key").write_text("token")
        locate(self.root, "discord.ops.key").write_text("http://discord.com/SECRET")
        locate(self.root, "webui.json").write_text('{"enabled": true}')
        locate(self.root, "webui.key").write_text("SECRET")
        protect_keys(self.root)
        self.assertFalse(self.check(discord={"enabled": True, "destinations": {"ops": ["*"]}}))
        self.assertIn("discord.ops.key is missing or is not", self.text())
        self.assertIn("exactly 64 characters", self.text())
        self.assertNotIn("SECRET", self.text())


class WizardTests(SetupCase):
    def run_wizard(self, answers, hidden, config=EXAMPLE):
        locate(self.root, "controller.json").write_text(json.dumps(config))
        answers, hidden = list(answers), list(hidden)
        self.prompts = []
        def ask(prompt):
            self.prompts.append(prompt)
            return answers.pop(0)
        api, original = self.api, module.ApiClient
        def client(url, path):
            original(url, path)  # real address validation
            return api
        core = SimpleNamespace(**{name: getattr(module, name) for name in
                                  ("ConfigStore", "Controller", "validate_config", "valid_name", "a2s_probe")},
                               ApiClient=client)
        class Rcon:
            private_address = staticmethod(module.RconClient.private_address)
            def __init__(rcon, root):
                rcon.root = pathlib.Path(root)
            def list_players(rcon, name, spec, *, timeout):
                if (rcon.root / f"rcon.{name}.key").read_text().strip() != "rcon-SECRET":
                    raise RuntimeError("RCON authentication rejected")
                return b"No Players Connected"
        core.RconClient = Rcon
        with patch.dict(os.environ, {"P_SERVER_UUID": "me", "SERVER_PORT": "65004"}):
            result = Wizard(self.root, ask=ask, secret=lambda _: hidden.pop(0), say=self.said.append, core=core).run()
        self.assertEqual((answers, hidden), ([], []))
        return result

    def test_complete_first_setup(self):
        self.assertTrue(self.run_wizard(
            ["panel.example.com", "https://panel.example.com/",       # corrected address
             "9", "1", "All", "island", "", "", "y", "", "", "",       # map; wrong password first; no query port
             "", "y", "y", "https://ark.example.com:443/", "", "10.0.0.9", ""],
            ["api-SECRET", "api-SECRET", "wrong", "rcon-SECRET", "https://example.com/x", HOOK]))
        config = json.loads(locate(self.root, "controller.json").read_text())
        self.assertEqual(config["panel_url"], "https://panel.example.com")
        self.assertFalse(config["enabled"])  # never activates live control
        self.assertEqual(list(config["servers"]), ["island"])
        self.assertEqual(config["servers"]["island"]["rcon_host"], "10.0.0.5")  # the private allocation
        self.assertNotIn("groups", config)
        self.assertTrue(config["players"]["enabled"] and config["health"]["enabled"] and config["discord"]["enabled"])
        module.validate_config(config)
        for name, value in (("api.key", "api-SECRET"), ("rcon.island.key", "rcon-SECRET"), ("discord.ops.key", HOOK)):
            self.assertEqual(locate(self.root, name).read_text().strip(), value)
            self.assertEqual(self.mode(name), 0o600)
        self.assertEqual(load_settings(self.root)["origin"], "https://ark.example.com")
        self.assertNotIn("Controller [ffffffff]", self.text())
        self.assertNotIn("SECRET", self.text() + "".join(self.prompts))
        self.assertIn("CHECK PASSED", self.text())
        self.assertEqual(json.loads(locate(self.root, "controller.json.previous").read_text()), EXAMPLE)
        self.assertEqual(self.api.events, [])

    def test_declined_setup_saves_nothing(self):
        self.assertFalse(self.run_wizard(
            ["https://panel.example.com", "2", "", "10.0.0.5", "", "27016", "n", "n", "n", "n"], ["k", "rcon-SECRET"]))
        self.assertEqual({p.name for p in self.root.rglob("*") if p.is_file()}, {"controller.json"})
        self.assertEqual(json.loads(locate(self.root, "controller.json").read_text()), EXAMPLE)

    def test_rerun_keeps_existing_values(self):
        config = {**copy.deepcopy(CONFIG), "enabled": True, "groups": {"cluster": ["island"]}, "players": {"warnings_seconds": [60]}}
        config["servers"]["island"].update(rcon_host="10.0.0.7", rcon_port=27021)
        locate(self.root, "api.key").write_text("old")
        self.assertTrue(self.run_wizard(["", "", "", "n", "n", ""], [""], config))  # keep everything
        saved = json.loads(locate(self.root, "controller.json").read_text())
        self.assertEqual(saved, {**config, "players": {"warnings_seconds": [60], "enabled": True}, "health": {"enabled": True}})
        self.assertEqual(locate(self.root, "api.key").read_text().strip(), "old")
        self.assertIn("run update prepare before the restart", self.text())

    def test_requires_a_terminal(self):
        with patch("sys.stdin", io.StringIO("")), self.assertRaises(SystemExit) as stop:
            ark_setup.main()
        self.assertIn("docker exec -it", str(stop.exception))


class StartTests(SetupCase):
    def test_invalid_configuration_has_a_readable_error(self):
        with patch.object(module, "ROOT", self.root):
            for raw, expected in ((None, "missing"), (b'{\n "enabled": true,\n}', "near line"), (b'{"a": "\xff"}', "UTF-8"),
                                  (b'{"panel_url": "http://x", "servers": {}}', "HTTPS origin")):
                if raw is not None:
                    locate(self.root, "controller.json").write_bytes(raw)
                with self.subTest(expected), self.assertRaises(SystemExit) as stop:
                    module.main()
                self.assertIn("CONFIGURATION ERROR", str(stop.exception))
                self.assertIn(expected, str(stop.exception))

    def test_api_client_reads_permissions_and_all_pages(self):
        locate(self.root, "api.key").write_text("k")
        api = module.ApiClient("https://panel.example.com", locate(self.root, "api.key"))
        seen = []
        def reply(request, timeout):
            seen.append(request.full_url)
            if request.full_url.endswith("/servers/01234567"):
                return io.BytesIO(b'{"meta": {"user_permissions": ["control.start"]}}')
            allocation = {"attributes": {"ip": "10.0.0.5"}}
            item = {"attributes": {"identifier": "01234567", "uuid": "u", "name": "x",
                                   "relationships": {"allocations": {"data": [allocation]}}}}
            return io.BytesIO(json.dumps({"data": [item], "meta": {"pagination": {"total_pages": 2}}}).encode())
        api.opener = SimpleNamespace(open=reply)
        self.assertEqual(api.permissions("01234567"), ["control.start"])
        self.assertEqual([x["addresses"] for x in api.servers()], [["10.0.0.5"]] * 2)
        self.assertEqual(seen, ["https://panel.example.com/api/client/servers/01234567",
                                "https://panel.example.com/api/client?page=1", "https://panel.example.com/api/client?page=2"])


if __name__ == "__main__":
    unittest.main()
