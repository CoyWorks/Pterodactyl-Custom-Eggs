import unittest

import paths  # noqa: F401
import test_activity
from ark_mod_list import ModList, combined, list_settings, mod_number, wanted
from ark_web import event_text
from test_activity import ISLAND, RAGNAROK
from test_controller import module

A, B, C = "731604991", "859750100", "1999447172"


class ModListTests(unittest.TestCase):
    def setUp(self):
        self.base = test_activity.ModTests("test_differences_and_order")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.ctl, self.api, self.events = self.base.ctl, self.base.api, self.base.events
        self.base.updates.update({A: 100, B: 100, C: 100})
        self.values = {ISLAND: f"{A},{B}", RAGNAROK: f"{A}"}
        self.editable, self.done = True, []
        self.command = '"${SERVER_MAP}?listen?GameModIds=${MOD_ID}" -server'
        self.api.startup = lambda sid: (self.command, {"MOD_ID": (self.values[sid], self.editable)})
        self.api.set_variable = lambda sid, name, value: self.done.append((sid, name)) or self.values.__setitem__(sid, value)
        test = self

        class Store:
            def change(self, edit):
                edit(test.ctl.config)
                module.validate_config(test.ctl.config)
        self.list = ModList(self.ctl, Store(), self.base.mods)
        self.lists = lambda: {"island": {"mods": self.values[ISLAND].split(","), "source": "start"}, "ragnarok": {"mods": self.values[RAGNAROK].split(","), "source": "start"}}
        self.base.mods.lists = self.lists
        self.backups = []
        run = self.ctl.run
        self.ctl.run = lambda action, names, **options: self.backups.append((action, list(names))) or self.backup_works if action == "backup" else run(action, names, **options)
        self.backup_works = True

    def save(self, entries):
        return self.list.apply(entries, self.list.preview(entries)["maps"])

    def test_list_of_what_the_maps_have_now(self):
        self.assertEqual(combined({"a": [A, B, C], "b": [A, C]}, True), [{"id": A, "maps": "all"}, {"id": B, "maps": ["a"]}, {"id": C, "maps": "all"}])
        self.assertEqual(combined({"a": [A], "b": [C, A]}, False), [{"id": C, "maps": ["b"]}, {"id": A, "maps": ["a", "b"]}])
        view = self.list.view(self.lists())
        self.assertEqual((view["entries"], view["saved"]), ([{"id": A, "maps": "all"}, {"id": B, "maps": ["island"]}], False))
        self.assertFalse(any(row["differs"] for row in view["maps"]))

    def test_add_for_all_and_keep_one_for_a_single_map(self):
        entries = [{"id": C, "maps": "all"}, {"id": A, "maps": "all"}, {"id": B, "maps": ["island"]}]
        rows = {row["map"]: row for row in self.list.preview(entries)["maps"]}
        self.assertEqual((rows["island"]["added"], rows["island"]["removed"], rows["island"]["order"]), ([C], [], False))
        self.assertEqual(self.done, [])
        self.assertTrue(self.save(entries))
        self.assertEqual(self.values, {ISLAND: f"{C},{A},{B}", RAGNAROK: f"{C},{A}"})
        self.assertEqual(self.backups, [])  # nothing was removed
        self.assertEqual(wanted(self.ctl.config["mod_list"], "ragnarok"), [C, A])
        self.assertEqual([event["kind"] for event in self.events], ["mods_changed"] * 2)
        self.values[RAGNAROK] = A  # changed in the panel
        view = self.list.view(self.lists())
        self.assertEqual([(row["map"], row["differs"]) for row in view["maps"]], [("island", False), ("ragnarok", True)])

    def test_a_backup_comes_before_a_removal(self):
        self.ctl.config["backup"] = {"enabled": True, "method": "panel"}
        entries = [{"id": A, "maps": "all"}]
        self.backup_works = False
        self.assertFalse(self.save(entries))
        self.assertEqual((self.backups, self.done), ([("backup", ["island"])], []))
        self.assertEqual(self.events[-1]["kind"], "mods_change_failed")
        self.backup_works = True
        self.assertTrue(self.save(entries))
        self.assertEqual(self.values[ISLAND], A)
        undone = self.list.undo("island")
        self.assertEqual(wanted(undone, "island"), [A, B])
        self.assertEqual(wanted(undone, "ragnarok"), [A])
        self.assertTrue(self.save(undone))
        self.assertEqual(self.values[ISLAND], f"{A},{B}")
        with self.assertRaises(ValueError):
            self.list.undo("ragnarok")

    def test_changes_that_are_not_possible(self):
        entries = [{"id": A, "maps": "all"}, {"id": "424242", "maps": ["ragnarok"]}]
        row = self.list.preview(entries)["maps"][1]
        self.assertIn("not found on Steam", row["error"])
        for command, text in (('"Map?listen" -server', "ActiveMods"), ('"Map?GameModIds=731604991"', "ActiveMods"), ('"Map?GameModIds={{OTHER}}"', "hidden")):
            self.command = command
            self.assertIn(text, self.list.preview(entries)["maps"][0]["error"])
        self.command, self.editable = '"Map?GameModIds={{MOD_ID}}?Port=1"', False
        self.assertIn("read-only", self.list.preview(entries)["maps"][0]["error"])
        self.api.startup = lambda sid: (_ for _ in ()).throw(RuntimeError("API HTTP 403: startup"))
        self.assertIn("Startup > Read", self.list.preview(entries)["maps"][0]["error"])
        self.assertFalse(self.done)

    def test_change_in_the_panel_and_missing_permission(self):
        entries = [{"id": A, "maps": "all"}, {"id": C, "maps": "all"}]
        rows = self.list.preview(entries)["maps"]
        self.values[ISLAND] = B
        said = []
        self.ctl.log = said.append
        self.assertFalse(self.list.apply(entries, rows))
        self.assertEqual(self.values, {ISLAND: B, RAGNAROK: f"{A},{C}"})  # the other map still succeeds
        self.assertIn(("mods_partly_changed", ["island"]), [(event["kind"], event.get("maps")) for event in self.events])
        self.assertTrue(any("changed in the panel meanwhile" in line for line in said))
        self.api.set_variable = lambda *_: (_ for _ in ()).throw(RuntimeError("API HTTP 403: startup/variable"))
        self.assertFalse(self.save(entries))
        self.assertTrue(any("Startup > Update" in line for line in said))
        self.api.set_variable = lambda *_: None
        self.assertFalse(self.save(entries))
        self.assertTrue(any("another value" in line for line in said))

    def test_input(self):
        link = "https://steamcommunity.com/sharedfiles/filedetails/?id=731604991&searchtext=s"
        self.assertEqual([mod_number(x) for x in (link, " 731604991 ", "steamcommunity.com/workshop/filedetails/?l=dutch&id=731604991")], [A] * 3)
        for bad in ("", None, "abc", "https://example.com/?id=731604991", "https://steamcommunity.com.evil.test/sharedfiles/filedetails/?id=731604991", "12"):
            with self.subTest(bad), self.assertRaises(ValueError):
                mod_number(bad)
        self.assertEqual(self.list.find(link), {"id": A, "title": f"Mod {A}"})
        with self.assertRaises(ValueError):
            self.list.find("424242")
        for bad in ("x", [A], [{"id": A}], [{"id": A, "maps": []}], [{"id": A, "maps": ["nowhere"]}], [{"id": "x", "maps": "all"}], [{"id": A, "maps": "all"}] * 2,
                    [{"id": A, "maps": ["island", "island"]}], [{"id": 5, "maps": "all"}]):
            with self.subTest(bad), self.assertRaises(ValueError):
                list_settings({"servers": self.ctl.servers, "mod_list": bad})
        with self.assertRaises(ValueError):
            self.list.preview(None)
        for kind in ("mods_changed", "mods_change_failed"):
            self.assertIsNotNone(event_text({"kind": kind}))


if __name__ == "__main__":
    unittest.main()
