import io
import json
import unittest

import paths  # noqa: F401
from ark_game import GameUpdates, fetch_latest, game_check_enabled, parse_manifest
from ark_settings import startup_variable
from ark_web import event_text
import test_activity
from test_activity import ISLAND, RAGNAROK


def manifest(build, extra=""):
    return f'"AppState"\n{{\n\t"appid"\t\t"376030"\n\t"buildid"\t\t"{build}"\n\t"LastUpdated"\t\t"1766117045"\n{extra}}}\n'.encode()


class GameTests(unittest.TestCase):
    def setUp(self):
        self.base = test_activity.ModTests("test_differences_and_order")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.ctl, self.api = self.base.ctl, self.base.api
        self.files, self.reads = {ISLAND: manifest(100), RAGNAROK: manifest(100)}, []
        self.api.file_contents = lambda sid, path, max_bytes: self.reads.append(sid) or self.files[sid]
        self.newest = {"build": 200, "at": int(self.ctl.wall()) - 10}
        self.game = GameUpdates(self.ctl, self.base.monitor, self.base.mods, fetch=lambda: dict(self.newest))

    def rows(self, **options):
        return {row["map"]: row for row in self.game.view(**options)["rows"]}

    def test_old_and_current_and_what_to_do(self):
        servers = self.api.servers
        self.api.servers = lambda: [{**row, "auto_update": row["identifier"] == ISLAND} for row in servers()]
        rows = self.rows()
        self.assertEqual([(row["state"], row["running"], row["auto"], row["stuck"]) for row in rows.values()], [("old", True, True, False), ("old", False, False, False)])
        self.assertEqual(self.rows()["island"]["build"], 100)
        self.assertEqual(len(self.reads), 2)  # not read again without a start, because the panel logs every read
        self.files[ISLAND] = manifest(200)
        self.assertEqual(self.rows(refresh=True)["island"]["state"], "current")
        self.assertTrue(self.game.view()["differs"])
        self.assertEqual([event["kind"] for event in self.base.events], ["game_updated"])

    def test_unknown_is_never_old(self):
        self.files[ISLAND] = b"nothing"
        self.files[RAGNAROK] = manifest(100, '"UserConfig"\n{\n"BetaKey"\t\t"test"\n}\n')
        rows = self.rows()
        self.assertEqual([(row["state"], row["note"]) for row in rows.values()], [("unknown", "not readable"), ("unknown", "uses a beta branch")])
        self.game.latest = None
        self.game.fetch = lambda: (_ for _ in ()).throw(TimeoutError())
        self.game.tried = None
        self.files[RAGNAROK] = manifest(100)
        view = self.game.view(refresh=True)
        self.assertIn("not known (TimeoutError)", view["error"])
        self.assertEqual({row["state"] for row in view["rows"]}, {"unknown"})
        self.game.check()
        self.assertNotIn("island", self.game.reasons)
        self.game.show()

    def test_each_set_of_updates_gives_one_restart(self):
        self.game.check()
        self.assertEqual(self.game.due(["island", "ragnarok"]), ["island"])  # ragnarok is offline
        self.assertEqual(self.game.due(["island"]), ["island"])  # nothing was restarted yet
        self.assertEqual(self.game.due(["island"], done=True), ["island"])
        self.assertEqual(self.game.due(["island"]), [])
        self.newest["build"] = 300
        self.base.time += 7200
        self.game.check()
        self.assertEqual(self.game.due(["island"]), ["island"])

    def test_background_check_only_when_wanted(self):
        self.game.watch()
        self.assertEqual(self.reads, [])
        self.assertFalse(self.game.wanted())
        self.ctl.config["scheduler"] = {"enabled": True, "schedules": [{"name": "u", "action": "update", "target": "all", "time": "05:00", "timezone": "UTC", "days": [1]}]}
        self.assertTrue(self.game.wanted())
        self.ctl.config["game_check"] = True
        self.game.watch()
        self.game.watch()
        told = [event for event in self.base.events if event["kind"] == "game_update_available"]
        self.assertEqual([event["maps"] for event in told], [["island"]])
        for kind in ("game_update_available", "game_updated"):
            self.assertIsNotNone(event_text({"kind": kind}))
        with self.assertRaises(ValueError):
            game_check_enabled({"game_check": "yes"})

    def test_answers_from_outside(self):
        self.assertEqual(parse_manifest(manifest(21241282)), {"build": 21241282, "at": 1766117045, "beta": False})
        with self.assertRaises(ValueError):
            parse_manifest(b'"buildid" "x"')
        def opener(answer):
            return type("Opener", (), {"open": lambda _, request, timeout: io.BytesIO(json.dumps(answer).encode())})()
        good = {"data": {"376030": {"depots": {"branches": {"public": {"buildid": "21241282", "timeupdated": "1766117045"}}}}}}
        self.assertEqual(fetch_latest(opener=opener(good)), {"build": 21241282, "at": 1766117045})
        good["data"]["376030"]["depots"]["branches"]["public"]["buildid"] = "<script>"
        for answer in (good, {}, {"data": {}}):
            with self.subTest(answer), self.assertRaises((ValueError, KeyError)):
                fetch_latest(opener=opener(answer))
        item = {"relationships": {"variables": {"data": [{"attributes": {"env_variable": "AUTO_UPDATE", "server_value": None, "default_value": "1"}}]}}}
        self.assertEqual((startup_variable(item, "AUTO_UPDATE"), startup_variable(item, "OTHER"), startup_variable({}, "AUTO_UPDATE")), ("1", None, None))


if __name__ == "__main__":
    unittest.main()
