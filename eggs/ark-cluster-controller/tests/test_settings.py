import copy
import io
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace

import paths
from ark_settings import MapSettings, SettingsReader, compare, decode, label, parse, startup_overrides
from ark_settings_catalog import CATALOG, GAME, USER
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = "01234567", "89abcdef"
SERVER_INI = """; comment SECRETcomment
[ServerSettings]
TamingSpeedMultiplier=3.500000
harvestamountmultiplier=2
serverPVE=True
ServerAdminPassword=SECRETadmin
ServerPassword=
CustomDynamicConfigUrl="http://user:SECRETurl@example.com"
MyModToken=SECRETtoken
SomeUnknown=abc
Webby=x?password=SECRETinline
BabyMatureSpeedMultiplier=10

[SessionSettings]
SessionName="My ARK"

[SomeMod]
Setting=SECRETmod
PreventFreeFloors=True
NumberOfStructures=12.500000
DoorPassword=1234567
UnknownRate=1.000000

[/script/shootergame.shootergameusersettings]
LastServer=SECRETlast
"""
GAME_INI = """[/script/shootergame.shootergamemode]
MatingIntervalMultiplier=0.5
MatingIntervalMultiplier=0.2
PerLevelStatsMultiplier_Player[7]=5.0
OverrideNamedEngramEntries=(EngramClassName="A",EngramHidden=True)
OverrideNamedEngramEntries=(EngramClassName="B",EngramHidden=True)
bDisableFriendlyFire=perhaps
"""


class SettingsTests(unittest.TestCase):
    def rows(self, **maps):
        return {row["name"]: row for row in compare(maps)}

    def test_catalog(self):
        self.assertGreater(len(CATALOG), 250)
        self.assertEqual(CATALOG[USER, "serversettings", "tamingspeedmultiplier"]["default"], "1.0")
        self.assertEqual({entry["kind"] for entry in CATALOG.values()}, {"bool", "int", "float", "text"})
        self.assertNotIn("bdisablewirelesscrafting", {name for _, _, name in CATALOG})  # ASA only
        self.assertEqual([label(x) for x in ("TamingSpeedMultiplier", "bPvEAllowTribeWar", "serverPVE", "PreventOfflinePvPInterval", "RCONPort")],
                         ["Taming speed multiplier", "PvE allow tribe war", "Server PvE", "Prevent offline PvP interval", "RCON port"])

    def test_values_defaults_and_differences(self):
        one = MapSettings({USER: SERVER_INI, GAME: GAME_INI})
        two = MapSettings({USER: "[ServerSettings]\nTamingSpeedMultiplier=3.5\nXPMultiplier=1\n", GAME: None})
        rows = self.rows(one=one, two=two)
        self.assertEqual(rows["TamingSpeedMultiplier"]["cells"]["one"]["value"], "3.5")
        categories = [row["category"] for row in compare({"one": one, "two": two})]
        self.assertEqual(len(set(categories)), sum(a != b for a, b in zip(categories, [None, *categories])))  # each once
        self.assertFalse(rows["TamingSpeedMultiplier"]["differs"])  # 3.500000 and 3.5
        self.assertTrue(rows["TamingSpeedMultiplier"]["changed"])
        self.assertFalse(rows["XPMultiplier"]["changed"])  # written down, but equal to the default
        self.assertFalse(rows["XPMultiplier"]["differs"])
        self.assertTrue(rows["HarvestAmountMultiplier"]["differs"])
        self.assertEqual(rows["HarvestAmountMultiplier"]["cells"]["two"], {"value": "1", "source": "default"})
        self.assertEqual(rows["MatingIntervalMultiplier"]["cells"]["one"], {"value": "0.5 / 0.2", "source": "conflict"})
        self.assertEqual(rows["OverrideNamedEngramEntries"]["cells"]["one"]["value"], "2 lines")
        self.assertEqual(rows["PerLevelStatsMultiplier_Player[7]"]["label"], "Players per level: Weight")
        self.assertEqual(rows["SomeUnknown"]["cells"]["two"]["source"], "unset")
        text = "\n".join(one.warnings)
        for part in ("MatingIntervalMultiplier is set 2 times", "bDisableFriendlyFire has a value that does not fit",
                     "BabyMatureSpeedMultiplier is in GameUserSettings.ini [ServerSettings], but belongs in Game.ini"):
            self.assertIn(part, text)

    def test_no_secret_survives_reading(self):
        one = MapSettings({USER: SERVER_INI, GAME: GAME_INI})
        self.assertNotIn("SECRET", repr(vars(one)))
        rows = self.rows(one=one, two=MapSettings({USER: "[ServerSettings]\n", GAME: ""}))
        self.assertNotIn("SECRET", json.dumps(rows))
        self.assertEqual(rows["ServerAdminPassword"]["cells"]["one"], {"value": None, "source": "hidden"})
        self.assertEqual(rows["ServerPassword"]["cells"]["one"]["source"], "unset")  # empty: no password
        self.assertNotIn("LastServer", rows)
        self.assertEqual(rows["Setting"]["cells"]["one"]["source"], "hidden")
        self.assertEqual(rows["DoorPassword"]["cells"]["one"]["source"], "hidden")
        self.assertNotIn("1234567", json.dumps(rows))

    def test_lists_and_mod_settings_are_visible(self):
        crate = '[/script/shootergame.shootergamemode]\nConfigOverrideSupplyCrateItems=(SupplyCrateClassString="Token_Tauri_Url_C",Quantity=%d)\n'
        rows = self.rows(one=MapSettings({USER: SERVER_INI, GAME: crate % 1}), two=MapSettings({USER: "[S]\n", GAME: crate % 2}))
        self.assertTrue(rows["ConfigOverrideSupplyCrateItems"]["differs"])
        self.assertIn("Token_Tauri", rows["ConfigOverrideSupplyCrateItems"]["cells"]["one"]["value"])
        self.assertEqual(rows["PreventFreeFloors"]["cells"]["one"]["value"], "True")
        self.assertEqual(rows["NumberOfStructures"]["cells"]["one"]["value"], "12.5")
        self.assertEqual((rows["UnknownRate"]["label"], rows["UnknownRate"]["cells"]["one"]["value"]), ("Unknown rate (SomeMod)", "1"))

    def test_encodings_and_odd_lines(self):
        text = "[ServerSettings]\r\nSessionName=Müller\r\n"
        for raw in (text.encode("utf-16"), text.encode("utf-8-sig"), text.encode(), text.encode("cp1252")):
            self.assertEqual(parse(decode(raw)), ([("ServerSettings", "SessionName", "Müller")], 0))
        self.assertEqual(parse("A=1\n[S]\nno sign\n=2\n//x\n#y\n"), ([], 3))

    def test_start_command_overrides_the_file(self):
        found = startup_overrides("./ShooterGameServer X?listen?TamingSpeedMultiplier=9?ServerAdminPassword=SECRET?XPMultiplier=[hidden]?Port=1 -log")
        self.assertEqual(found, {"tamingspeedmultiplier": "9", "port": "1"})
        cell = self.rows(one=MapSettings({USER: SERVER_INI, GAME: None}, found))["TamingSpeedMultiplier"]["cells"]["one"]
        self.assertEqual(cell, {"value": "9", "source": "start"})


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.said, self.reads, self.t = [], [], 0
        self.api = FakeApi()
        self.files = {ISLAND: {USER: SERVER_INI, GAME: GAME_INI}, RAGNAROK: {USER: "[ServerSettings]\nTamingSpeedMultiplier=2\n"}}
        self.api.list_files = lambda sid, folder: {"data": [{"attributes": {"name": name, "is_file": True}} for name in self.files[sid]]}
        self.api.file_contents = self.contents
        self.api.servers = lambda: []
        config = copy.deepcopy(CONFIG)
        for spec in config["servers"].values():
            spec["game_settings"] = "read"
        self.ctl = module.Controller(config, self.api, rcon=self.api, log=self.said.append, clock=lambda: self.t)
        self.reader = SettingsReader(self.ctl)

    def contents(self, sid, path, *, max_bytes):
        self.reads.append((sid, path))
        found = self.files[sid][path.rpartition("/")[2]]
        if isinstance(found, Exception):
            raise found
        return found.encode()

    def test_reads_two_fixed_files_only_when_allowed_and_requested(self):
        self.assertEqual(self.reads, [])
        self.ctl.config["servers"]["ragnarok"]["game_settings"] = "off"
        result = self.reader.read()
        folder = "ShooterGame/Saved/Config/LinuxServer/"
        self.assertEqual(self.reads, [(ISLAND, folder + USER), (ISLAND, folder + GAME)])
        self.assertEqual((result["maps"], result["unread"]), (["island"], ["ragnarok"]))
        self.reader.read()
        self.reader.read(refresh=True)  # a second click within seconds
        self.assertEqual(len(self.reads), 2)
        self.t = 11
        self.reader.read(refresh=True)
        self.assertEqual(len(self.reads), 4)
        self.assertEqual(self.api.events, [])

    def test_one_failure_does_not_hide_the_other_map(self):
        self.files[ISLAND][USER] = RuntimeError("API HTTP 403: files/contents")
        result = self.reader.read()
        self.assertEqual(result["maps"], ["ragnarok"])
        self.assertIn("Read content", result["errors"]["island"])
        self.assertEqual(result["missing"], {"ragnarok": [GAME]})
        self.t = 11
        del self.files[ISLAND][USER]
        self.assertIn("start the map once", self.reader.read(refresh=True)["errors"]["island"])

    def test_console(self):
        self.reader.show([])
        text = "\n".join(self.said)
        self.assertIn("TamingSpeedMultiplier: island=3.5, ragnarok=2 (default 1)", text)
        self.assertIn("ServerAdminPassword: island=set, hidden, ragnarok=not set", text)
        self.assertNotIn("SECRET", text)
        self.reader.show(["ragnarok"])
        self.assertIn("1 setting(s) changed on ragnarok.", self.said[-1])
        for bad in (["nowhere"], ["island", "x"]):
            with self.assertRaises(ValueError):
                self.reader.show(bad)

    def test_configuration_is_explicit(self):
        config = copy.deepcopy(CONFIG)
        module.validate_config(config)
        for bad in ("write", True, None):
            config["servers"]["island"]["game_settings"] = bad
            with self.assertRaises(ValueError):
                module.validate_config(config)
        spec = {}
        module.ConfigStore.apply_options(spec, ["game_settings=read"])
        self.assertEqual(spec, {"game_settings": "read"})

    def test_api_request_is_bounded_and_encoded(self):
        with tempfile.TemporaryDirectory() as folder:
            key = pathlib.Path(folder) / "api.key"
            key.write_text("k")
            api, asked = module.ApiClient("https://panel.example.com", key), []
            api.opener = SimpleNamespace(open=lambda request, timeout: asked.append(request) or io.BytesIO(b"x" * 50))
            self.assertEqual(api.file_contents(ISLAND, "A b/Game.ini", max_bytes=50), b"x" * 50)
            self.assertEqual((asked[0].method, asked[0].full_url.rpartition("/")[2]), ("GET", "contents?file=%2FA+b%2FGame.ini"))
            with self.assertRaises(RuntimeError):
                api.file_contents(ISLAND, "Game.ini", max_bytes=49)


if __name__ == "__main__":
    unittest.main()
