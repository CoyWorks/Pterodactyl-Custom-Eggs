import json
import pathlib
import tempfile
import threading
import unittest

import paths  # noqa: F401
from ark_player_list import FILE, FOLDER as LISTS, PlayerList, parse
from ark_settings import exclusive_join
from ark_settings_catalog import USER
from ark_web import WebConsole, event_text
from test_controller import module
from test_settings_edit import ISLAND, RAGNAROK, EditorCase, Panel

ROY, OLD, NEW = "1234567890123456789", "76561198000000001", "76561198000000002"


class ListPanel(Panel):
    """Adds the folder with the player lists to the simulated panel."""

    def __init__(self):
        super().__init__()
        self.lists, self.broken, self.exclusive = {sid: {} for sid in self.states}, None, set()

    def servers(self):
        return [{**item, "exclusive": item["identifier"] in self.exclusive} for item in super().servers()]

    def list_files(self, sid, folder):
        if folder != LISTS:
            return super().list_files(sid, folder)
        if self.broken == "read":
            raise RuntimeError("API HTTP 403: files/list")
        return {"data": [{"attributes": {"name": name}} for name in self.lists[sid]]}

    def file_contents(self, sid, path, *, max_bytes):
        return self.lists[sid][path.rpartition("/")[2]] if path.startswith(LISTS) else super().file_contents(sid, path, max_bytes=max_bytes)

    def write_file(self, sid, path, content):
        if not path.startswith(LISTS):
            return super().write_file(sid, path, content)
        assert self.states[sid] == "offline"
        if self.broken == "refuse":
            raise RuntimeError("API HTTP 403: files/write")
        if self.broken == "cut" and path.endswith(FILE):
            content = content[:25]
        self.lists[sid][path.rpartition("/")[2]] = content
        if self.broken == "lost answer":
            raise RuntimeError("API connection failed")
        return None

    def list_players(self, name, spec, *, timeout):
        return self.replies[name]


class PlayerListTests(EditorCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = pathlib.Path(folder.name) / "player-list.json"
        super().setUp()

    def restart(self):
        if not isinstance(self.api, ListPanel):
            self.api = ListPanel()
            self.api.states = dict.fromkeys(self.api.states, "offline")
        super().restart()
        self.list = PlayerList(self.ctl, self.editor, self.file, module.atomic_write)

    def do(self, thread):
        if thread:
            thread.join(10)

    def ids(self, sid=ISLAND):
        return self.api.lists[sid].get(FILE, b"").decode().split()

    def kinds(self):
        return [event["kind"] for event in self.events if event["kind"].startswith("player_list")]

    def row(self, alias="island"):
        return next(row for row in self.list.view(refresh=True)["maps"] if row["map"] == alias)

    def test_existing_files_are_joined_and_removal_reaches_every_map(self):
        self.api.lists[ISLAND][FILE] = f"{OLD}\r\n".encode()
        self.api.lists[RAGNAROK][FILE] = f"\ufeff{NEW}\n\nnote\n".encode()
        self.do(self.list.put(ROY, "Roy  L", "admin"))
        self.assertEqual(self.ids(), [OLD])  # not in sync yet
        self.do(self.list.sync("island", True))
        self.do(self.list.sync("ragnarok", True))
        self.assertCountEqual(self.ids(), [ROY, OLD, NEW])
        self.assertCountEqual(self.ids(RAGNAROK), [ROY, OLD, NEW])
        self.assertIn(b"note", self.api.lists[RAGNAROK][FILE + ".before-controller"])
        self.do(self.list.remove(OLD))
        self.assertCountEqual(self.ids(), [ROY, NEW])
        self.assertCountEqual(self.ids(RAGNAROK), [ROY, NEW])
        self.assertEqual(self.row()["state"], "same")
        self.assertEqual(self.list.view()["players"][0], {"id": ROY, "name": "Roy L", "note": "admin"})
        self.assertNotIn(ROY, json.dumps(self.events))
        self.assertNotIn("Roy", json.dumps(self.events))

    def test_running_map_waits_for_the_next_start(self):
        self.do(self.list.put(ROY))
        self.do(self.list.sync("island", True))
        self.api.states[ISLAND] = "running"
        self.do(self.list.put(NEW))
        self.assertEqual((self.ids(), self.row()["state"]), ([ROY], "waiting"))
        self.api.states[ISLAND] = "offline"
        self.assertTrue(self.ctl.run("start", ["island"]))
        self.assertEqual(self.ids(), [ROY, NEW])

    def test_change_by_hand_is_not_overwritten(self):
        self.do(self.list.put(ROY))
        self.do(self.list.sync("island", True))
        for mode, expected in (("add", [ROY, NEW, OLD]), ("overwrite", [ROY, NEW, OLD])):
            hand = [ROY, OLD] if mode == "add" else [ROY]
            self.api.lists[ISLAND][FILE] = "\n".join(hand).encode()
            if mode == "add":
                self.do(self.list.put(NEW))
            else:
                self.do(self.list.spread())
            self.assertEqual(self.ids(), hand)
            self.assertEqual(self.row()["state"], "conflict")
            self.assertEqual(self.kinds()[-1], "player_list_conflict")
            self.do(self.list.resolve("island", mode))
            self.assertCountEqual(self.ids(), expected)
        self.assertEqual(self.kinds().count("player_list_conflict"), 2)

    def test_nobody_gets_locked_out(self):
        with self.assertRaisesRegex(ValueError, "at least one player"):
            self.list.sync("island", True)
        error = self.editor.preview("UseExclusiveList", "True", ["island"])["maps"][0]["error"]
        self.assertIn("in sync", error)
        self.assertIsNone(self.editor.preview("XPMultiplier", "2", ["island"])["maps"][0]["error"])
        self.do(self.list.put(ROY))
        self.do(self.list.sync("island", True))
        with self.assertRaisesRegex(ValueError, "last player"):
            self.list.remove(ROY)
        self.assertIsNone(self.editor.preview("UseExclusiveList", "True", ["island"])["maps"][0]["error"])
        # The file disappears between the preview and the start: the setting is not applied, the map starts.
        self.api.states[ISLAND] = "running"
        self.queue("True", name="UseExclusiveList")
        self.api.states[ISLAND] = "offline"
        self.list.sync("island", False)
        self.api.lists[ISLAND].clear()
        self.assertTrue(self.ctl.run("start", ["island"]))
        self.assertNotIn("UseExclusiveList", self.text())
        self.assertEqual(self.status(), ["failed"])

    def test_list_comes_before_the_setting(self):
        self.do(self.list.put(ROY))
        self.api.states[ISLAND] = "running"
        self.do(self.list.sync("island", True))
        self.queue("True", name="UseExclusiveList")
        self.assertEqual(self.ids(), [])
        self.api.states[ISLAND] = "offline"
        self.assertTrue(self.ctl.run("start", ["island"]))
        self.assertEqual(self.ids(), [ROY])
        self.assertIn("UseExclusiveList=True", self.text())
        self.assertEqual(self.row()["exclusive"], "on")

    def test_failures_keep_the_map_startable(self):
        self.do(self.list.put(ROY))
        self.do(self.list.sync("island", True))
        for broken in ("refuse", "read"):
            self.api.broken = broken
            self.do(self.list.put(NEW if broken == "refuse" else OLD))
            self.assertEqual(self.kinds()[-1], "player_list_failed")
            self.assertEqual(self.ids(), [ROY])
            self.assertTrue(self.ctl.run("start", ["island"]))
            self.api.states[ISLAND] = "offline"
        self.assertEqual(self.row()["state"], "error")
        self.api.broken = "lost answer"
        self.do(self.list.spread())
        self.api.broken = None
        self.do(self.list.spread())
        self.assertCountEqual(self.ids(), [ROY, NEW, OLD])
        self.api.broken = "cut"
        self.do(self.list.remove(OLD))
        self.assertEqual(self.kinds()[-1], "player_list_failed")
        self.api.broken = None
        self.assertEqual(self.row()["state"], "conflict")
        real, sid = self.api.write_file, self.ctl.sid("island")
        self.api.lists[sid][FILE] = f"{ROY}\n{NEW}\n{OLD}\n".encode()
        cut = iter([True])

        def once(sid, path, content):
            return real(sid, path, content[:25] if path.endswith(FILE) and next(cut, False) else content)
        self.api.write_file = once
        self.do(self.list.spread())
        self.assertCountEqual(self.ids(), [ROY, NEW, OLD])  # the old list went back
        self.assertIn("the old one is in place", "\n".join(self.said))
        self.api.broken, self.api.lists[sid][FILE] = "cut", b"1"
        self.assertEqual(self.row()["state"], "conflict")

    def test_not_while_blocked_or_without_write_mode(self):
        self.do(self.list.put(ROY))
        self.do(self.list.sync("island", True))
        self.ctl.manual_maintenance_pending = True
        self.do(self.list.put(NEW))
        self.assertEqual(self.ids(), [ROY])
        self.ctl.manual_maintenance_pending = False
        self.ctl.config["servers"]["island"]["game_settings"] = "read"
        self.do(self.list.spread())
        self.assertEqual(self.ids(), [ROY])
        with self.assertRaisesRegex(ValueError, "not turned on"):
            self.list.sync("island", True)
        self.do(self.list.sync("island", False))
        self.assertEqual(self.ids(), [ROY])

    def test_input_and_broken_file(self):
        for number, name, note in (("123", "", ""), ("7656119800000000x", "", ""), (f"{OLD}\n{NEW}", "", ""), (None, "", ""), (int(OLD), "", ""),
                                   (OLD, "x" * 41, ""), (OLD, "a\u202eb", ""), (OLD, None, ""), (OLD, "", "x" * 101)):
            with self.subTest(number=number, name=name), self.assertRaises(ValueError):
                self.list.put(number, name, note)
        self.assertFalse(self.file.exists())
        for raw in ("{", "[]", '{"version": 1, "players": {"1": {"name": "", "note": ""}}, "maps": {}}', '{"version": 1, "players": {}, "maps": []}'):
            self.file.write_text(raw)
            with self.subTest(raw), self.assertRaisesRegex(ValueError, "not valid"):
                self.list.put(OLD)
            self.assertEqual(self.file.read_text(), raw)
            self.assertTrue(self.ctl.run("start", ["island"]))
            self.api.states[ISLAND] = "offline"

    def test_parsing(self):
        self.assertEqual(parse(f"{OLD}\n {ROY} \r\n{OLD}\n12\n; x\n".encode()), ([OLD, ROY], 2))
        self.assertTrue(exclusive_join("./ShooterGameServer TheIsland?listen -server -ExclusiveJoin -log"))
        self.assertFalse(exclusive_join("./ShooterGameServer TheIsland -noexclusivejoin -exclusivejoinx"))
        self.assertFalse(exclusive_join(None))

    def test_online_players(self):
        self.api.states = dict.fromkeys(self.api.states, "running")
        self.api.replies = {"island": f"0. Roy, L, {ROY}\n1. Other, {OLD}\n".encode(), "ragnarok": b"0. Strange, ???"}
        self.do(self.list.put(OLD))
        answer = self.list.online()
        self.assertEqual([(item["name"], item["id"], item["known"]) for item in answer["online"]], [("Roy, L", ROY, False), ("Other", OLD, True)])
        self.assertEqual(answer["unread"], ["ragnarok"])
        self.api.replies["ragnarok"] = b"No Players Connected"
        self.assertEqual(self.list.online()["unread"], [])
        self.assertNotIn(ROY, self.file.read_text() + "".join(self.said))

    def test_dashboard_and_console(self):
        web = WebConsole(self.ctl, None, self.file, {}, clock=lambda: 0)
        self.assertIsNone(web.player_post("/api/players/save", {}))
        web.editor, web.whitelist = self.editor, self.list
        web.player_post("/api/players/save", {"id": ROY, "name": "Roy", "note": ""})
        for path, data in (("/api/players/save", {"id": ROY}), ("/api/players/other", {}), ("/api/players/online", {"x": 1})):
            self.assertIsNone(web.player_post(path, data))
        with self.assertRaises(ValueError):
            web.player_post("/api/players/sync", {"map": "island", "on": "yes"})
        self.ctl.enabled = False
        with self.assertRaisesRegex(ValueError, "read-only"):
            web.player_post("/api/players/remove", {"id": ROY})
        self.ctl.enabled = True
        self.assertEqual(web.player_list()["players"][0]["name"], "Roy")
        self.api.exclusive = {RAGNAROK}
        for command in (["add", NEW, "New", "one"], ["sync", "island", "on"], ["remove", NEW], []):
            self.list.command(command)
        for part in (f"{ROY} | Roy", "ragnarok: not in sync; only listed players: on (start command)"):
            self.assertIn(part, self.said)
        with self.assertRaises(ValueError):
            self.list.command(["add"])
        for kind in ("player_list_written", "player_list_failed", "player_list_conflict"):
            self.assertIsNotNone(event_text({"kind": kind}))
        for thread in threading.enumerate():
            if thread.name == "ark-player-list":
                thread.join(10)
        self.file.write_text("{")
        self.assertIn("not valid", web.player_list()["error"])
        self.assertNotIn(USER, web.player_list()["error"])


if __name__ == "__main__":
    unittest.main()
