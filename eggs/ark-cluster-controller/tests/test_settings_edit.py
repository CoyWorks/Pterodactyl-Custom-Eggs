import copy
import io
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace

import paths  # noqa: F401
from ark_journal import Journal
from ark_settings import FOLDER, SettingsReader
from ark_settings_catalog import GAME, USER
from ark_settings_edit import COPY, Rejected, SettingsEditor, clean_value, edit, editable, open_text, reference
from ark_web import WebConsole, event_text
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = "01234567", "89abcdef"
INI = "; mine\r\n[ServerSettings]\r\nTamingSpeedMultiplier=3.5\r\nServerAdminPassword=SECRET=1\r\n\r\n[SessionSettings]\r\nSessionName=My ARK\r\n"


class EditTests(unittest.TestCase):
    def test_only_the_intended_line_changes(self):
        text, old, new = edit(INI, "ServerSettings", "TamingSpeedMultiplier", "5")
        self.assertEqual((old, new), ("TamingSpeedMultiplier=3.5", "TamingSpeedMultiplier=5"))
        self.assertEqual(text, INI.replace("=3.5", "=5"))
        self.assertEqual(edit(INI, "serversettings", "tamingspeedmultiplier", "5")[0], text)  # names are not case-sensitive
        self.assertEqual(edit(INI, "ServerSettings", "TamingSpeedMultiplier", None)[0], INI.replace("TamingSpeedMultiplier=3.5\r\n", ""))
        self.assertEqual(edit(INI, "ServerSettings", "XPMultiplier", None), (INI, None, None))

    def test_new_lines_and_sections(self):
        text = edit(INI, "ServerSettings", "XPMultiplier", "2")[0]
        self.assertEqual(text, INI.replace("SECRET=1\r\n", "SECRET=1\r\nXPMultiplier=2\r\n"))
        self.assertEqual(edit("[A]\nx=1", "B", "y", "2")[0], "[A]\nx=1\n\n[B]\ny=2\n")
        self.assertEqual(edit("[A]\nx=1", "A", "y", "2")[0], "[A]\nx=1\ny=2\n")
        self.assertEqual(edit("[A]\n\n[B]\nx=1\n", "A", "y", "2")[0], "[A]\ny=2\n\n[B]\nx=1\n")
        self.assertEqual(edit("", "A", "y", "2")[0], "[A]\ny=2\n")
        self.assertEqual(edit('[A]\ny = "old" \n;y=3\n', "A", "y", "new")[0], '[A]\ny ="new"\n;y=3\n')
        with self.assertRaises(Rejected):
            edit("[A]\ny=1\ny=2\n", "A", "y", "3")

    def test_every_encoding_survives(self):
        for raw in (INI.encode(), INI.encode("utf-16"), b"\xfe\xff" + INI.encode("utf-16-be"), INI.encode("utf-8-sig"),
                    INI.replace("mine", "Müller").encode("cp1252"), b"", b"[A]\n\x00\x85\xff=1\n"):
            text, encode = open_text(raw)
            self.assertEqual(encode(text), raw)

    def test_values(self):
        for name, value, expected in (("TamingSpeedMultiplier", "5.50", "5.5"), ("TamingSpeedMultiplier", " 10 ", "10"), ("serverPVE", "true", "True"),
                                      ("MaxPlayers", "070", "70"), ("SessionName", "It's ours", "It's ours"), ("XPMultiplier", None, None)):
            self.assertEqual(clean_value(name, value), expected)
        for name, value in (("TamingSpeedMultiplier", "-1"), ("TamingSpeedMultiplier", "nan"), ("TamingSpeedMultiplier", "1e9"), ("TamingSpeedMultiplier", 5),
                            ("TamingSpeedMultiplier", "1\nServerAdminPassword=x"), ("serverPVE", "1"), ("MaxPlayers", "1.5"), ("SessionName", "a\nb"),
                            ("SessionName", 'a"b'), ("SessionName", ""), ("ServerAdminPassword", "x"), ("RCONPort", "1"), ("RCONEnabled", "False"),
                            ("ActiveMods", "1"), ("CustomDynamicConfigUrl", "x"), ("Unknown", "1"), (None, "1")):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                clean_value(name, value)
        self.assertFalse(editable("SpectatorPassword"))


class Panel(FakeApi):
    """File storage with failures at a chosen write."""

    def __init__(self):
        super().__init__()
        self.files = {sid: {USER: INI.encode()} for sid in self.states}
        self.writes, self.fail = [], {}

    def servers(self):
        return [{"identifier": sid, "overrides": self.overrides.get(sid, {})} for sid in self.states]

    overrides = {}

    def list_files(self, sid, folder):
        assert folder == FOLDER
        return {"data": [{"attributes": {"name": name, "is_file": True}} for name in self.files[sid]]}

    def file_contents(self, sid, path, *, max_bytes):
        return self.files[sid][path.rpartition("/")[2]]

    def write_file(self, sid, path, content):
        name = path.rpartition("/")[2]
        self.writes.append(name)
        assert self.states[sid] == "offline", "written while online"
        action = self.fail.get(len(self.writes))
        if action == "refuse":
            raise RuntimeError("API HTTP 403: files/write")
        if action == "cut":
            self.files[sid][name] = content[:20]
            raise RuntimeError("API connection failed: TimeoutError")
        if action == "lost answer":
            self.files[sid][name] = content
            raise RuntimeError("API connection failed: TimeoutError")
        self.files[sid][name] = content


class EditorCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = pathlib.Path(tmp.name) / "db"
        self.api, self.said, self.events = Panel(), [], []
        self.restart()

    def restart(self):
        """A new controller process with the same journal."""
        journal = Journal(self.path, say=self.said.append)
        self.addCleanup(journal.close)
        config = copy.deepcopy(CONFIG)
        for spec in config["servers"].values():
            spec["game_settings"] = "write"
        self.ctl = module.Controller(config, self.api, rcon=self.api, log=self.said.append, sleep=lambda _: None, journal=journal)
        self.ctl.event_sink = self.events.append
        self.editor = SettingsEditor(self.ctl, SettingsReader(self.ctl))

    def queue(self, value="5", maps=("island",), name="TamingSpeedMultiplier"):
        self.editor.queue(name, value, list(maps), "web").join(10)

    def text(self, sid=ISLAND, name=USER):
        return self.api.files[sid][name].decode()

    def status(self):
        return [item["status"] for item in self.editor.changes()]

    def starts(self):
        return [event for event in self.api.events if event[0] == "start"]


MODS = ("[ServerSettings]\nMaxPlayers=70\nActiveMods=1\nNewThing=2.50\n[Builders Mod]\nStructures=4\nFree=True\nMaxPlayers=5\nRCONPort=1\n"
        "ApiToken=5\nNote=hello\nOffset=-1\nTwice=1\nTwice=2\n")


class ExistingSettingTests(EditorCase):
    """Settings outside the catalog: change a line that is there, never add or remove one."""

    def setUp(self):
        super().setUp()
        self.api.files[ISLAND][USER] = MODS.encode()
        self.api.files[ISLAND][GAME] = (b"[/script/shootergame.shootergamemode]\nPerLevelStatsMultiplier_DinoTamed[9]=2\nXPMultiplier=2\n"
                                        b"[/Game/Other_C]\nConfigOverrideSupplyCrateItems=(a)\nConfigOverrideSupplyCrateItems=(b)\n")
        self.api.states[ISLAND] = "offline"

    def rows(self):
        return {(row["section"], row["name"]): row for row in self.editor.reader.read(refresh=True)["rows"]}

    def test_which_rows_can_be_changed(self):
        rows = self.rows()
        refs = {key[1]: reference(row) for key, row in rows.items() if "|" in (reference(row)[0] or "")}
        self.assertEqual(refs, {
            "NewThing": (f"{USER}|ServerSettings|NewThing", "float"), "Structures": (f"{USER}|Builders Mod|Structures", "float"),
            "Free": (f"{USER}|Builders Mod|Free", "bool"), "MaxPlayers": (f"{USER}|Builders Mod|MaxPlayers", "float"),
            "Offset": (f"{USER}|Builders Mod|Offset", "float"),
            "PerLevelStatsMultiplier_DinoTamed[9]": (f"{GAME}|/script/shootergame.shootergamemode|PerLevelStatsMultiplier_DinoTamed[9]", "float")})
        self.assertIsNone(reference(rows["/script/shootergame.shootergamemode", "XPMultiplier"])[0])  # in the wrong file
        crates = rows["/Game/Other_C", "ConfigOverrideSupplyCrateItems"]
        self.assertEqual(crates["cells"]["island"]["value"], "2 lines")
        self.assertIn("/Game/Other_C", crates["label"])

    def test_change_and_undo(self):
        name = f"{USER}|Builders Mod|MaxPlayers"
        self.queue("8", name=name)
        self.assertEqual(self.text(), MODS.replace("MaxPlayers=5", "MaxPlayers=8"))  # not the one of ARK itself
        item = self.editor.changes()[0]
        self.assertEqual((item["name"], item["ref"], item["previous"], item["status"]), ("MaxPlayers", name, "5", "applied"))
        self.queue(item["previous"], name=name)
        self.assertEqual(self.text(), MODS)
        self.queue("3", name=f"{GAME}|/script/shootergame.shootergamemode|PerLevelStatsMultiplier_DinoTamed[9]")
        self.assertIn("DinoTamed[9]=3\n", self.text(name=GAME))

    def test_start_command_of_ark_does_not_block_a_mod(self):
        self.api.overrides = {ISLAND: {"maxplayers": "12"}}
        self.assertIsNone(self.editor.preview(f"{USER}|Builders Mod|MaxPlayers", "8", ["island"])["maps"][0]["error"])
        self.assertIn("start command", self.editor.preview("MaxPlayers", "8", ["island"])["maps"][0]["error"])

    def test_refusals(self):
        def error(name, value, alias="island"):
            return self.editor.preview(f"{USER}|Builders Mod|{name}", value, [alias])["maps"][0]["error"]
        self.assertIn("add it there first", error("Missing", "1"))
        self.assertIn("add it there first", error("Structures", "1", "ragnarok"))
        self.assertIn("True or False", error("Free", "1"))
        self.assertIn("a number", error("Structures", "True"))
        self.assertIn("only be changed in the file", error("Note", "1"))
        self.assertIn("occurs 2 times", error("Twice", "1"))
        for name, value in (("Structures", None), ("Structures", "x"), ("Structures", "1\nA=2"), ("Structures", "99999999999"), ("ApiToken", "1"),
                            ("RCONPort", "2"), ("ConfigOverrideSupplyCrateItems", "1")):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                error(name, value)
        for name in ("Other.ini|A|B", "../x|A|B", f"{USER}||B", f"{USER}|A|", f"{USER}|ServerSettings|ActiveMods", f"{USER}|A|B\nC", f"{USER}|A"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.editor.preview(name, "1", ["island"])

    def test_console_uses_the_short_name(self):
        self.editor.command(["set", "island", "structures", "6"])
        for thread in threading.enumerate():
            if thread.name == "ark-settings":
                thread.join(10)
        self.assertIn("Structures=6\n", self.text())
        self.api.files[ISLAND][USER] = MODS.replace("Offset", "NewThing").encode()
        self.editor.reader.cached = None
        with self.assertRaisesRegex(ValueError, "more than one section"):
            self.editor.command(["set", "island", "NewThing", "1"])


class EditorTests(EditorCase):
    def test_running_map_waits_for_the_next_start(self):
        self.queue()
        self.assertEqual((self.api.writes, self.status(), self.text()), ([], ["waiting"], INI))
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual(self.api.writes, [USER + COPY, USER])
        self.assertEqual(self.text(), INI.replace("=3.5", "=5"))
        self.assertEqual(self.text(name=USER + COPY), INI)
        self.assertEqual(self.starts(), [("start", ISLAND)])
        change, = self.editor.changes()
        self.assertEqual((change["status"], change["previous"], change["value"]), ("applied", "3.5", "5"))
        self.assertEqual(self.text(RAGNAROK), INI)

    def test_offline_map_is_changed_immediately_and_not_started(self):
        self.api.states[ISLAND] = "offline"
        self.queue()
        self.assertEqual((self.status(), self.starts()), (["applied"], []))
        self.queue(None)
        self.assertNotIn("TamingSpeed", self.text())
        self.queue("0.5", name="MatingIntervalMultiplier")  # Game.ini does not exist yet
        self.assertEqual(self.text(name=GAME), "[/script/shootergame.shootergamemode]\nMatingIntervalMultiplier=0.5\n")

    def test_newer_change_replaces_and_cancel_works(self):
        self.queue("5")
        self.queue("6")
        self.queue("2", name="XPMultiplier")
        self.assertEqual(sorted(self.status()), ["replaced", "waiting", "waiting"])
        self.editor.cancel(self.editor.changes()[0]["id"])
        for bad in (999, "1", True, self.editor.changes()[-1]["id"]):
            with self.assertRaises(ValueError):
                self.editor.cancel(bad)
        self.ctl.run_target("restart", "island")
        self.assertEqual(self.text(), INI.replace("=3.5", "=6"))

    def test_refusal_keeps_the_file_and_starts_the_map(self):
        self.queue()
        self.api.fail = {1: "refuse"}
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual((self.text(), self.status()), (INI, ["waiting"]))
        self.assertIn("give the API account File: Create", "\n".join(self.said))
        self.assertIn("setting_failed", [event["kind"] for event in self.events])

    def test_cut_write_is_undone(self):
        self.queue()
        self.api.fail = {2: "cut"}
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual((self.text(), self.status()), (INI, ["waiting"]))

    def test_lost_answer_after_a_good_write_counts_as_applied(self):
        self.queue()
        self.api.fail = {2: "lost answer"}
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual((self.text(), self.status()), (INI.replace("=3.5", "=5"), ["applied"]))

    def test_damaged_file_blocks_the_start_until_it_is_repaired(self):
        self.queue()
        self.api.fail = {number: "cut" for number in range(2, 40)}
        self.assertFalse(self.ctl.run_target("restart", "island"))
        self.assertEqual((self.starts(), self.status()), ([], ["writing"]))
        self.assertIn("NOT STARTED", "\n".join(self.said))
        self.assertNotIn("SECRET", "\n".join(self.said) + json.dumps(self.events))
        self.api.fail = {}  # the panel works again: the next start repairs and continues
        self.restart()
        self.assertTrue(self.ctl.run_target("start", "island"))
        self.assertEqual((self.text(), self.status()), (INI.replace("=3.5", "=5"), ["applied"]))

    def test_controller_crash_during_a_write(self):
        new = INI.replace("=3.5", "=5")
        class Killed(BaseException):
            pass
        for left, expected in ((INI, new), (new, new), (new[:30], new), ("", new)):
            with self.subTest(left=left[:40]):
                self.api.files[ISLAND], self.api.states[ISLAND] = {USER: INI.encode()}, "running"
                self.queue()
                self.api.states[ISLAND] = "offline"
                def dies(sid, path, content, real=self.api.write_file):
                    if path.endswith(USER):
                        self.api.files[sid][USER] = left.encode()
                        raise Killed
                    real(sid, path, content)
                self.api.write_file = dies
                with self.assertRaises(Killed):
                    self.editor.apply("island")
                del self.api.write_file
                self.restart()
                self.api.events.clear()
                self.assertTrue(self.ctl.run_target("start", "island"))
                self.assertEqual(self.text(), expected)
                self.assertEqual(self.editor.changes()[0]["status"], "applied")

    def test_manual_edit_after_a_crash_is_never_overwritten(self):
        self.queue()
        self.api.states[ISLAND] = "offline"
        item, = self.ctl.journal.waiting_changes(ISLAND)
        self.ctl.journal.start_changes([item["id"]], "x", "y")
        self.assertFalse(self.ctl.run_target("start", "island"))
        self.assertEqual((self.text(), self.starts()), (INI, []))
        self.assertTrue(self.editor.command(["accept", "island"]))
        self.assertTrue(self.ctl.run_target("start", "island"))
        self.assertEqual(self.text(), INI)

    def test_double_setting_fails_without_blocking(self):
        self.api.files[ISLAND][USER] = INI.replace("[Session", "TamingSpeedMultiplier=4\r\n[Session").encode()
        self.queue()
        self.queue("2", name="XPMultiplier")
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual(sorted(self.status()), ["applied", "failed"])

    def test_preview_and_limits(self):
        self.api.states[RAGNAROK] = "offline"
        plan = self.editor.preview("TamingSpeedMultiplier", "5", ["island", "ragnarok"])
        self.assertEqual([(row["before"], row["after"], row["when"]) for row in plan["maps"]],
                         [("TamingSpeedMultiplier=3.5", "TamingSpeedMultiplier=5", "start"), ("TamingSpeedMultiplier=3.5", "TamingSpeedMultiplier=5", "now")])
        self.assertEqual(self.api.writes, [])
        self.assertIn("already", self.editor.preview("TamingSpeedMultiplier", "3.5", ["island"])["maps"][0]["error"])
        self.api.overrides = {ISLAND: {"maxplayers": "12"}}
        self.assertIn("start command", self.editor.preview("MaxPlayers", "20", ["island"])["maps"][0]["error"])
        self.ctl.config["servers"]["island"]["game_settings"] = "read"
        for maps in (["island"], ["nowhere"], [], "island", ["ragnarok", "ragnarok"], [["ragnarok"]]):
            with self.subTest(maps=maps), self.assertRaises(ValueError):
                self.editor.preview("TamingSpeedMultiplier", "5", maps)

    def test_switched_off_keeps_waiting(self):
        self.queue()
        self.ctl.config["servers"]["island"]["game_settings"] = "read"
        self.assertTrue(self.ctl.run_target("restart", "island"))
        self.assertEqual((self.text(), self.status()), (INI, ["waiting"]))

    def test_console(self):
        self.assertTrue(self.editor.command(["set", "all", "SessionName", "Our", "new", "ARK"]))
        self.assertIn("island: SessionName=My ARK → SessionName=Our new ARK at the next start", "\n".join(self.said))
        self.assertTrue(self.editor.command(["changes"]))
        self.assertTrue(self.editor.command(["cancel", str(self.editor.changes()[0]["id"])]))
        self.assertFalse(self.editor.command([]))
        self.assertFalse(self.editor.command(["island"]))

    def test_web_token_stands_for_one_change(self):
        web = WebConsole(self.ctl, None, None, {})
        web.editor, web.settings_reader = self.editor, self.editor.reader
        plan = web.plan_setting("TamingSpeedMultiplier", "5", ["island"])
        for token in ("x", None, plan["token"]):  # a wrong attempt ends the preview
            with self.assertRaises(ValueError):
                web.save_setting(token)
        token, sid = web.plan_setting("TamingSpeedMultiplier", "5", ["island"])["token"], self.ctl.servers["island"]["id"]
        self.ctl.servers["island"]["id"] = "fedcba98"  # the name now stands for another server
        with self.assertRaises(ValueError):
            web.save_setting(token)
        self.ctl.servers["island"]["id"] = sid
        web.save_setting(web.plan_setting("TamingSpeedMultiplier", "5", ["island"])["token"])
        page = web.game_settings()
        self.assertEqual((page["writable"], [x["status"] for x in page["changes"]]), (["island", "ragnarok"], ["waiting"]))
        self.assertNotIn("SECRET", json.dumps(page))
        self.assertFalse(next(row for row in page["rows"] if row["name"] == "ServerAdminPassword")["editable"])
        web.cancel_setting(page["changes"][0]["id"])
        self.ctl.enabled = False
        with self.assertRaises(ValueError):
            web.plan_setting("TamingSpeedMultiplier", "5", ["island"])
        self.assertEqual(event_text({"kind": "setting_applied", "setting": "XPMultiplier"})[0], "Game setting changed: XPMultiplier")
        self.assertEqual(event_text({"kind": "setting_applied", "setting": "<b>"})[0], "Game setting changed")

    def test_api_sends_exact_bytes(self):
        key = self.path.with_name("api.key")
        key.write_text("k")
        api, asked = module.ApiClient("https://panel.example.com", key), []
        api.opener = SimpleNamespace(open=lambda request, timeout: asked.append(request) or io.BytesIO(b""))
        for content in (b"\xff\xfea\x00", b""):
            api.write_file(ISLAND, "A/Game.ini", content)
            self.assertEqual((asked[-1].method, asked[-1].data, asked[-1].get_header("Content-type")), ("POST", content, "text/plain"))
            self.assertTrue(asked[-1].full_url.endswith("/files/write?file=%2FA%2FGame.ini"))


if __name__ == "__main__":
    unittest.main()
