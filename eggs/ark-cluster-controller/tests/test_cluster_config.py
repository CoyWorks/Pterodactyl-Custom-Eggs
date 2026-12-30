import copy
import json
import pathlib
import tempfile
import threading
import unittest
from unittest.mock import patch

import paths
from test_controller import CONFIG, FakeApi, module


class ClusterConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = pathlib.Path(self.temp.name) / "controller.json"
        self.original = (json.dumps(CONFIG) + "\n").encode()
        self.path.write_bytes(self.original)
        self.api = FakeApi()
        self.api.states["fedcba98"] = "offline"
        self.logs = []
        self.ctl = module.Controller(copy.deepcopy(CONFIG), self.api, rcon=self.api, sleep=lambda _: None, log=self.logs.append)
        self.store = module.ConfigStore(self.path, self.ctl, self.original)

    def cmd(self, line):
        self.store.command(module.shlex.split(line))

    def test_existing_config_and_runtime_add(self):
        self.assertEqual(self.ctl.selected("all"), ["island", "ragnarok"])
        self.cmd("map add aberration fedcba98 query_host=ark.example.invalid query_port=27017")
        self.assertEqual(self.ctl.selected("all"), ["island", "ragnarok", "aberration"])
        self.assertEqual(json.loads(self.path.read_bytes())["servers"]["aberration"]["query_port"], 27017)
        self.assertEqual(self.store.previous.read_bytes(), self.original)
        self.assertEqual(self.api.events, [])
        self.assertTrue(self.ctl.run_target("start", "aberration"))
        self.assertEqual(self.api.events, [("start", "fedcba98")])

    def test_duplicate_invalid_and_unreachable_add_leave_config_unchanged(self):
        for command in ("map add third 01234567", "map add third invalid", "map add third abcdef01",
                        "map add third fedcba98 query_host=ark.example.invalid", "map add third fedcba98 query_host=https://invalid query_port=123"):
            with self.subTest(command=command), self.assertRaises((ValueError, RuntimeError)):
                self.cmd(command)
            self.assertEqual(self.path.read_bytes(), self.original)
            self.assertEqual(self.ctl.selected("all"), ["island", "ragnarok"])
        self.assertFalse(self.store.previous.exists())
        self.assertEqual(self.api.events, [])

    def test_disable_and_groups_do_not_power_servers(self):
        self.cmd("group set duo island ragnarok")
        self.cmd("map disable ragnarok")
        self.assertEqual(self.ctl.selected("all"), ["island"])
        self.assertEqual(self.ctl.selected("duo"), ["island"])
        self.assertEqual(self.ctl.selected("duo", include_disabled=True), ["island", "ragnarok"])
        self.assertEqual(self.api.events, [])
        self.assertFalse(self.ctl.run_target("stop", "ragnarok"))
        self.assertFalse(self.ctl.run("stop", ["ragnarok"]))
        self.assertTrue(self.ctl.run_target("stop", "duo"))
        self.assertEqual([e for e in self.api.events if e[0] == "stop"], [("stop", "01234567")])
        self.assertEqual(self.api.states["89abcdef"], "running")

    def test_remove_requires_group_cleanup(self):
        self.cmd("group set duo island ragnarok")
        with self.assertRaises(ValueError):
            self.cmd("map remove ragnarok")
        self.cmd("group set duo island")
        self.cmd("map remove ragnarok")
        self.assertNotIn("ragnarok", self.ctl.servers)
        self.assertEqual(self.api.events, [])

    def test_disabled_map_can_be_removed_and_empty_roster_is_safe(self):
        self.cmd("map disable island")
        self.cmd("map remove island")
        self.cmd("map remove ragnarok")
        self.assertEqual(self.ctl.selected("all"), [])
        self.assertFalse(self.ctl.run_target("stop", "all"))
        self.assertFalse(self.ctl.run_target("start", "all"))
        self.assertEqual(self.api.events, [])

    def test_groups_validate_names_and_members(self):
        for command in ("group set all island", "group set island ragnarok",
                        "group set duo island island", "group set duo unknown"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.cmd(command)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_edit_preserves_case_and_supports_endpoints(self):
        self.cmd('map edit island save_command="SaveWorld" rcon_host=127.0.0.1 rcon_port=27020')
        self.assertEqual(self.ctl.servers["island"]["save_command"], "SaveWorld")
        self.cmd("map edit island rcon_host=- rcon_port=-")
        self.assertNotIn("rcon_host", self.ctl.servers["island"])

    def test_reload_invalid_keeps_active_and_refuses_console_overwrite(self):
        self.path.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.reload()
        with self.assertRaises(RuntimeError):
            self.cmd("map disable island")
        self.assertEqual(self.ctl.selected("all"), ["island", "ragnarok"])
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_valid_reload_no_autostart(self):
        candidate = copy.deepcopy(CONFIG)
        candidate["servers"]["aberration"] = {"id": "fedcba98"}
        self.path.write_text(json.dumps(candidate), encoding="utf-8")
        self.store.reload()
        self.assertIn("aberration", self.ctl.servers)
        self.assertEqual(self.store.previous.read_bytes(), self.original)
        self.assertEqual(self.api.events, [])

    def test_reload_refuses_panel_url_change(self):
        candidate = copy.deepcopy(CONFIG)
        candidate["panel_url"] = "https://different.example.invalid"
        self.path.write_text(json.dumps(candidate), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.reload()
        self.assertEqual(self.ctl.config["panel_url"], CONFIG["panel_url"])

    def test_disable_unreachable_allowed_enable_refused(self):
        del self.api.states["89abcdef"]
        self.cmd("map disable ragnarok")
        with self.assertRaises(RuntimeError):
            self.cmd("map enable ragnarok")
        self.assertFalse(self.ctl.servers["ragnarok"]["enabled"])

    def test_failed_replace_leaves_active_config_unchanged(self):
        original_write = module.atomic_write
        def fail_target(path, data):
            if path == self.path:
                raise OSError("disk error")
            original_write(path, data)
        with patch.object(module, "atomic_write", side_effect=fail_target):
            with self.assertRaises(OSError):
                self.cmd("map disable island")
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(self.store.previous.read_bytes(), self.original)
        self.assertEqual(self.ctl.selected("all"), ["island", "ragnarok"])

    def test_config_only_write_in_test_mode(self):
        self.ctl.enabled = False
        self.ctl.config["enabled"] = False
        self.cmd("map add aberration fedcba98")
        self.assertFalse(self.ctl.run_target("start", "aberration"))
        self.assertEqual(self.api.events, [])

    def test_config_changes_wait_for_active_operation(self):
        waiting, release, edit_begun, edit_done = (threading.Event() for _ in range(4))
        errors = []
        def block_wait(seconds):
            waiting.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
        self.ctl.sleep = block_wait
        def operate():
            try:
                self.ctl.run_target("stop", "all")
            except Exception as exc:
                errors.append(exc)
        def edit():
            edit_begun.set()
            try:
                self.cmd("map disable ragnarok")
            except Exception as exc:
                errors.append(exc)
            finally:
                edit_done.set()
        op = threading.Thread(target=operate)
        op.start()
        self.addCleanup(lambda: (release.set(), op.join(6)))
        self.assertTrue(waiting.wait(3))
        change = threading.Thread(target=edit)
        change.start()
        self.addCleanup(lambda: (release.set(), change.join(6)))
        self.assertTrue(edit_begun.wait(3))
        self.assertFalse(edit_done.wait(0.1))
        release.set()
        op.join(5)
        change.join(5)
        self.assertFalse(op.is_alive() or change.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(edit_done.is_set())
        self.assertEqual(self.api.states["89abcdef"], "offline")
        self.assertEqual(self.ctl.selected("all"), ["island"])


if __name__ == "__main__":
    unittest.main()
