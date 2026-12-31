import json
import pathlib
import tempfile
import unittest

import paths  # noqa: F401
from ark_profiles import Profiles
from ark_settings_catalog import USER
from ark_web import WebConsole, event_text
from test_controller import module
from test_settings_edit import ISLAND, RAGNAROK, EditorCase

NORMAL = ("[ServerSettings]\nTamingSpeedMultiplier=3.5\nXPMultiplier=2\nServerPassword=hunter2\nServerPVE=True\n[SessionSettings]\nSessionName=Mine\n"
          "[Builders]\nStructures=4\n")
OTHER = "[ServerSettings]\nTamingSpeedMultiplier=3.500000\nHarvestAmountMultiplier=5\nServerPassword=other\nServerPVE=true\n"


class ProfileTests(EditorCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = pathlib.Path(folder.name) / "settings-profiles.json"
        super().setUp()
        self.api.files = {ISLAND: {USER: NORMAL.encode()}, RAGNAROK: {USER: OTHER.encode()}}
        self.api.states = dict.fromkeys(self.api.states, "offline")

    def restart(self):
        super().restart()
        self.profiles = Profiles(self.ctl, self.editor.reader, self.editor, self.file, module.atomic_write)

    def fresh(self):
        self.editor.reader.cached = None

    def apply(self, name, maps):
        rows = self.editor.preview_many(self.profiles.values(name), maps)
        self.editor.queue_many(self.editor.ready(rows), "web").join(10)
        self.fresh()
        return rows

    def test_contents_of_a_new_profile(self):
        self.profiles.save(" Standard ", "island")
        values = self.profiles.values("Standard")
        self.assertEqual(values, {"TamingSpeedMultiplier": "3.5", "XPMultiplier": "2", "HarvestAmountMultiplier": None, "serverPVE": "True",
                                  f"{USER}|Builders|Structures": "4"})
        raw = self.file.read_text()
        self.assertNotIn("hunter2", raw)
        self.assertNotIn("Mine", raw)
        self.assertEqual(self.api.writes, [])

    def test_apply_change_and_undo(self):
        self.profiles.save("Standard", "island")
        rows = self.apply("Standard", ["island", "ragnarok"])
        self.assertEqual((rows[0]["changes"], rows[0]["same"]), ([], 5))
        self.assertEqual({item["name"] for item in rows[1]["changes"]}, {"XPMultiplier", "HarvestAmountMultiplier"})
        self.assertEqual(rows[1]["skipped"][0]["name"], "Structures")
        self.assertEqual(self.text(RAGNAROK), "[ServerSettings]\nTamingSpeedMultiplier=3.500000\nServerPassword=other\nServerPVE=true\nXPMultiplier=2\n")
        applied = [event for event in self.events if event["kind"] == "setting_applied"]
        self.assertEqual([event["setting"] for event in applied], ["2 settings"])
        self.assertEqual(event_text(applied[0])[0], "Game setting changed: 2 settings")
        changes = self.editor.changes()
        self.assertEqual(len({item["created"] for item in changes}), 1)
        alias, values = self.editor.undo_values([item["id"] for item in changes])
        self.assertEqual((alias, values), ("ragnarok", {"XPMultiplier": None, "HarvestAmountMultiplier": "5"}))
        self.editor.queue_many(self.editor.ready(self.editor.preview_many(values, [alias])), "web").join(10)
        self.assertCountEqual(self.text(RAGNAROK).split(), OTHER.split())
        for ids in ([], [999], ["1"], None):
            with self.subTest(ids), self.assertRaises(ValueError):
                self.editor.undo_values(ids)

    def test_event_and_back(self):
        """A second profile brings its settings into the next version of the first."""
        self.profiles.save("Standard", "ragnarok", ["HarvestAmountMultiplier"])
        self.queue("9", maps=("ragnarok",), name="HarvestAmountMultiplier")
        self.fresh()
        self.profiles.save("Event", "ragnarok", ["HarvestAmountMultiplier"])
        self.assertEqual([item["differs"]["ragnarok"] for item in self.profiles.view()], [0, 1])  # Event, Standard
        self.apply("Standard", ["ragnarok"])
        self.assertIn("HarvestAmountMultiplier=5\n", self.text(RAGNAROK))
        self.assertEqual([item["differs"]["ragnarok"] for item in self.profiles.view()], [1, 0])

    def test_setting_of_a_profile_stays_available(self):
        self.profiles.save("Event", "ragnarok", ["HarvestAmountMultiplier"])
        self.api.files[RAGNAROK][USER] = b"[ServerSettings]\n"
        self.fresh()
        self.assertIn(("HarvestAmountMultiplier", None), [(item["ref"], item["value"]) for item in self.profiles.candidates("island")])

    def test_start_command(self):
        self.profiles.save("Standard", "island", ["XPMultiplier", "TamingSpeedMultiplier"])
        self.api.overrides = {RAGNAROK: {"xpmultiplier": "2.0", "tamingspeedmultiplier": "9"}}
        row = self.editor.preview_many(self.profiles.values("Standard"), ["ragnarok"])[0]
        self.assertEqual((row["changes"], row["same"], [item["name"] for item in row["skipped"]]), ([], 1, ["TamingSpeedMultiplier"]))
        self.fresh()
        self.assertNotIn("XPMultiplier", [item["ref"] for item in self.profiles.candidates("ragnarok")])

    def test_replace_delete_and_refusals(self):
        self.profiles.save("Standard", "island")
        self.profiles.save("STANDARD", "ragnarok", ["XPMultiplier"])
        self.assertEqual(self.profiles.load(), {"STANDARD": {"XPMultiplier": None}})
        for name, alias, refs in (("", "island", None), ("a/b", "island", None), ("x" * 41, "island", None), (5, "island", None), ("a", "fjordur", None),
                                  ("a", "island", []), ("a", "island", ["ServerPassword"]), ("a", "island", ["SessionName"]), ("a", "island", "XPMultiplier")):
            with self.subTest(name=name, alias=alias, refs=refs), self.assertRaises(ValueError):
                self.profiles.save(name, alias, refs)
        for name in ("Unknown", None, 5):
            with self.assertRaises(ValueError):
                self.profiles.values(name)
        self.profiles.delete("STANDARD")
        with self.assertRaises(ValueError):
            self.profiles.delete("STANDARD")
        self.assertEqual(self.profiles.view(), [])

    def test_broken_file_is_kept(self):
        for raw in ("{", "[]", '{"version": 2, "profiles": {}}', '{"version": 1, "profiles": {"a": {}}}', '{"version": 1, "profiles": {"a": {"ServerPassword": "x"}}}',
                    '{"version": 1, "profiles": {"a": {"XPMultiplier": "1\\nA=2"}}}', '{"version": 1, "profiles": {"a": {"SessionName": "x"}}}',
                    '{"version": 1, "profiles": {"../a": {"XPMultiplier": "1"}}}', '{"version": 1, "profiles": {"a": ["XPMultiplier"]}}'):
            self.file.write_text(raw)
            with self.subTest(raw), self.assertRaisesRegex(ValueError, "not valid"):
                self.profiles.save("b", "island")
            self.assertEqual(self.file.read_text(), raw)

    def test_console(self):
        for command in (["save", "island", "My", "set"], [], ["show", "My", "set"], ["apply", "ragnarok", "My", "set"], ["delete", "My", "set"], []):
            self.profiles.command(command)
        text = "\n".join(self.said)
        for part in ("My set: 5 setting(s) | island: same, ragnarok: 3 differ", "HarvestAmountMultiplier=default", "ragnarok: Structures skipped",
                     "ragnarok: 2 change(s) now", "No profiles yet"):
            self.assertIn(part, text)
        with self.assertRaises(ValueError):
            self.profiles.command(["apply", "island"])

    def test_dashboard(self):
        web = WebConsole(self.ctl, None, self.file, {}, clock=lambda: 0)
        web.editor, web.settings_reader = self.editor, self.editor.reader
        self.assertIsNone(web.profile_post("/api/profiles/save", {}))
        web.profiles = self.profiles
        choices = web.profile_post("/api/profiles/choices", {"map": "island"})["settings"]
        self.assertEqual(web.profile_post("/api/profiles/save", {"name": "A", "map": "island", "settings": [item["ref"] for item in choices]}), {"count": 5})
        self.assertIsNone(web.profile_post("/api/profiles/save", {"name": "A", "map": "island", "settings": None}))
        self.assertIsNone(web.profile_post("/api/profiles/other", {"name": "A"}))
        self.assertEqual(web.profile_list()["profiles"][0]["differs"], {"island": 0, "ragnarok": 3})
        plan = web.profile_post("/api/profiles/preview", {"name": "A", "maps": ["island", "ragnarok"]})
        with self.assertRaises(ValueError):
            web.save_setting("wrong")
        with self.assertRaises(ValueError):
            web.save_setting(plan["token"])  # one attempt only
        plan = web.profile_post("/api/profiles/preview", {"name": "A", "maps": ["ragnarok"]})
        web.save_setting(plan["token"])
        self.assertIsNone(web.profile_post("/api/profiles/preview", {"name": "A", "maps": ["island"]})["token"])
        self.file.write_text("{")
        self.assertIn("not valid", web.profile_list()["error"])
        self.assertIn("settings-profiles.json", json.dumps(web.profile_list()))


if __name__ == "__main__":
    unittest.main()
