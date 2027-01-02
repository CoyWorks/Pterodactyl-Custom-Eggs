import copy
import datetime as dt
import pathlib
import tempfile
import unittest
import unittest.mock

import paths  # noqa: F401
from ark_maintenance import Scheduler, active_mode, mode_settings, next_allowed
from ark_schedules import Schedules, shifted
from ark_web import event_text
from test_controller import CONFIG, module
from test_maintenance import FakeRcon

ISLAND = CONFIG["servers"]["island"]["id"]
DAILY = [1, 2, 3, 4, 5, 6, 7]


def moment(text):
    return dt.datetime.fromisoformat(text).timestamp()


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = moment("2027-01-04T12:00:00+00:00")  # a Monday
        self.api, self.events = FakeRcon(), []
        config = copy.deepcopy(CONFIG)
        config["players"] = {"enabled": True, "warnings_seconds": []}
        root = pathlib.Path(folder.name)
        raw = module.json.dumps(config).encode()
        (root / "controller.json").write_bytes(raw)
        self.ctl = module.Controller(config, self.api, rcon=self.api, log=lambda _: None, sleep=lambda _: None, clock=lambda: self.now, wall=lambda: self.now)
        self.ctl.event_sink = self.events.append
        self.scheduler = Scheduler(self.ctl, root / "state.json", module.atomic_write, wall=lambda: self.now)
        self.schedules = Schedules(self.ctl, module.ConfigStore(root / "controller.json", self.ctl, raw), self.scheduler)

    def rows(self):
        return {row["name"]: row for row in self.schedules.view()["rows"]}

    def at(self, text):
        self.now = moment(text)
        self.scheduler.tick()

    def test_add_edit_turn_off_and_remove(self):
        self.schedules.save(None, "restart", "all", "05:00", [7, 1], "UTC")
        self.assertTrue(self.ctl.config["scheduler"]["enabled"])  # the first one turns schedules on
        row = self.rows()["all-restart-0500"]
        self.assertEqual((row["days"], row["next"]), ([1, 7], moment("2027-01-10T05:00:00+00:00")))
        self.schedules.switch(False)
        self.schedules.save(None, "restart", "all", "05:00", DAILY, "UTC")
        self.assertFalse(self.ctl.config["scheduler"]["enabled"])
        self.schedules.save("all-restart-0500", "save", "island", "06:30", DAILY, "Europe/Amsterdam")
        self.assertEqual(self.rows()["all-restart-0500"]["action"], "save")
        self.schedules.toggle("all-restart-0500", False)
        self.schedules.remove("all-restart-0500-2")
        self.assertEqual([(name, row["enabled"]) for name, row in self.rows().items()], [("all-restart-0500", False)])

    def test_wrong_input_changes_nothing(self):
        for values in (("explode", "all", "05:00", DAILY, "UTC"), ("save", "nowhere", "05:00", DAILY, "UTC"), ("save", "all", "25:00", DAILY, "UTC"),
                       ("save", "all", "05:00", [], "UTC"), ("save", "all", "05:00", "daily", "UTC"), ("save", "all", "05:00", [0], "UTC"),
                       ("save", "all", "05:00", DAILY, "Mars/Base"), ("save", "all", None, DAILY, "UTC")):
            with self.subTest(values), self.assertRaises(ValueError):
                self.schedules.save(None, *values)
        for opens, closes in (("10:00", "10:00"), ("x", "10:00"), ("10:00", None)):
            with self.subTest(opens), self.assertRaises(ValueError):
                self.schedules.hours("island", opens, closes, DAILY, "UTC")
        with self.assertRaises(ValueError):
            self.schedules.remove("unknown")
        self.ctl.config["players"] = {}
        with self.assertRaisesRegex(ValueError, "player check"):
            self.schedules.save(None, "stop", "all", "05:00", DAILY, "UTC")
        self.assertEqual(self.schedules.view()["rows"], [])

    def test_opening_hours_also_after_midnight(self):
        self.schedules.hours("island", "16:00", "23:00", [1, 7], "UTC")
        self.schedules.hours("ragnarok", "18:00", "01:30", [5, 7], "UTC")
        self.assertEqual({name: row["days"] for name, row in self.rows().items()},
                         {"island-start-1600": [1, 7], "island-stop-2300": [1, 7], "ragnarok-start-1800": [5, 7], "ragnarok-stop-0130": [1, 6]})
        self.assertEqual(shifted([1, 7]), [1, 2])
        self.api.states[ISLAND] = "offline"
        self.at("2027-01-04T16:00:05+00:00")
        self.assertEqual(self.api.states[ISLAND], "starting")
        self.api.states[ISLAND] = "running"
        self.at("2027-01-04T23:00:05+00:00")
        self.assertEqual(self.api.states[ISLAND], "offline")
        self.assertEqual(self.rows()["island-stop-2300"]["last"]["status"], "completed")

    def test_modes_hold_back_actions_until_they_end(self):
        self.schedules.hours("island", "16:00", "23:00", DAILY, "UTC")
        self.api.states[ISLAND] = "offline"
        self.schedules.mode("away", 2)
        rows = self.rows()
        self.assertEqual(rows["island-start-1600"]["next"], moment("2027-01-06T16:00:00+00:00"))
        self.assertEqual(rows["island-stop-2300"]["next"], moment("2027-01-04T23:00:00+00:00"))
        self.at("2027-01-04T16:00:05+00:00")
        self.assertEqual(self.api.states[ISLAND], "offline")
        self.assertEqual(self.rows()["island-start-1600"]["last"]["reason"], "mode is away")
        self.at("2027-01-06T16:00:05+00:00")  # ended by itself
        self.assertEqual(self.api.states[ISLAND], "starting")
        self.api.states[ISLAND] = "running"
        self.assertEqual(self.schedules.view()["mode"], {"name": "normal", "until": None})
        self.schedules.mode("keep-on")
        self.assertIsNone(self.rows()["island-stop-2300"]["next"])
        self.at("2027-01-06T23:00:05+00:00")
        self.assertEqual(self.api.states[ISLAND], "running")
        self.assertIn("mode_changed", [event["kind"] for event in self.events])
        self.assertEqual(event_text({"kind": "mode_changed", "mode": "away"})[0], "Mode for schedules: away")
        for name, days in (("party", None), ("away", 0), ("away", 366), ("normal", 3), ("away", "3")):
            with self.subTest(name=name, days=days), self.assertRaises(ValueError):
                self.schedules.mode(name, days)

    def test_mode_and_skip_reach_an_action_that_waits_for_players(self):
        self.api.players = {"island": b"0. Player, 123"}
        for change in (lambda: self.schedules.mode("paused"), lambda: self.scheduler.skip(self.scheduler.pending and next(iter(self.scheduler.pending.values()))["schedule"]["name"])):
            self.now = moment("2027-01-04T12:00:00+00:00")
            self.scheduler.history.clear()
            self.ctl.config.pop("scheduler", None)
            self.schedules.store.raw = module.json.dumps(self.ctl.config).encode()
            self.schedules.store.path.write_bytes(self.schedules.store.raw)
            self.schedules.save(None, "stop", "island", "13:00", DAILY, "UTC")
            self.at("2027-01-04T13:00:05+00:00")
            waiting = self.schedules.view()["waiting"]
            self.assertEqual([(w["action"], w["maps"], w["countdown"]) for w in waiting], [("stop", ["island"], False)])
            change()
            self.at("2027-01-04T13:00:20+00:00")
            self.assertEqual(self.schedules.view()["waiting"], [])
            self.assertEqual(self.rows()["island-stop-1300"]["last"]["status"], "skipped")
            self.assertEqual(self.api.states[ISLAND], "running")
        with self.assertRaises(ValueError):
            self.scheduler.skip("island-stop-1300")

    def test_mode_across_the_change_to_summer_time(self):
        item = {"name": "x", "action": "start", "target": "all", "time": "02:30", "timezone": "Europe/Amsterdam", "days": DAILY}
        config = {"scheduler": {"mode": {"name": "away", "until": "2027-03-28T00:00:00+01:00"}}}
        # 28 March has no 02:30, so the first time after the mode is a day later.
        self.assertEqual(next_allowed(item, dt.datetime.fromisoformat("2027-03-26T12:00:00+00:00"), config).isoformat(), "2027-03-29T02:30:00+02:00")

    def test_mode_configuration(self):
        for mode in ("away", {"name": "x"}, {"name": "away", "until": "soon"}, {"name": "away", "until": "2027-01-01T00:00:00"}, {"name": "away", "until": 5}, {"extra": 1}):
            with self.subTest(mode), self.assertRaises(ValueError):
                mode_settings({"scheduler": {"mode": mode}})
        self.assertEqual(active_mode({}, None), "normal")

    def test_update_restarts_only_maps_with_something_new(self):
        asked = []
        self.scheduler.outdated = lambda names, done=False: asked.append((list(names), done)) or [name for name in names if name == "island"]
        self.schedules.save(None, "update", "all", "13:00", DAILY, "UTC")
        self.at("2027-01-04T13:00:05+00:00")
        self.assertEqual([event[0] for event in self.api.events], ["save", "stop", "start"])
        self.assertEqual({event[1] for event in self.api.events}, {ISLAND})
        self.assertEqual(asked, [(["island", "ragnarok"], False), (["island"], True)])
        self.scheduler.outdated = lambda names, done=False: []
        self.at("2027-01-05T13:00:05+00:00")
        self.assertEqual(len(self.api.events), 3)
        self.assertEqual(self.rows()["all-update-1300"]["last"]["reason"], "nothing to update at the last check")
        asked.clear()
        self.scheduler.outdated = lambda names, done=False: asked.append(done) or ["island"]
        self.api.states[ISLAND] = "running"
        with unittest.mock.patch.object(self.ctl, "run", return_value=False) as run:
            self.at("2027-01-06T13:00:05+00:00")
        self.assertTrue(run.called)
        self.assertEqual(asked, [False])  # a refused restart does not count, so the next time tries again
        self.schedules.mode("away")
        self.assertIsNone(self.rows()["all-update-1300"]["next"])
        self.ctl.config["players"] = {}
        with self.assertRaisesRegex(ValueError, "player check"):
            self.schedules.save(None, "update", "all", "05:00", DAILY, "UTC")

    def test_a_planned_restart_goes_on_when_players_stay(self):
        self.ctl.config["players"]["warnings_seconds"] = [300, 60]
        self.schedules.store.raw = module.json.dumps(self.ctl.config).encode()
        self.schedules.store.path.write_bytes(self.schedules.store.raw)
        self.api.players = {"island": b"0. Player, 123"}
        self.schedules.save(None, "restart", "island", "13:00", DAILY, "UTC")
        self.assertEqual(self.rows()["island-restart-1300"]["online"], "continue")
        warned = []
        warn = self.ctl.players.warn
        self.ctl.players.warn = lambda names, seconds, **options: warned.append(seconds) or warn(names, seconds, **options)
        start = moment("2027-01-04T13:00:05+00:00")
        for second in range(0, 2090, 10):
            self.now = start + second
            self.scheduler.tick()
        self.assertEqual(self.api.events, [])  # 30 minutes of waiting and 5 minutes of countdown
        self.assertEqual(warned, [2100, 300, 60])
        for second in range(2090, 2120, 10):
            self.now = start + second
            self.scheduler.tick()
        self.assertEqual([event[0] for event in self.api.events], ["save", "stop", "start"])
        self.assertEqual(self.rows()["island-restart-1300"]["last"]["status"], "completed")

    def test_choice_for_players_who_stay(self):
        self.schedules.hours("island", "10:00", "23:00", DAILY, "UTC")
        self.schedules.hours("ragnarok", "10:00", "23:00", DAILY, "UTC", "continue")
        self.schedules.save(None, "restart", "all", "05:00", DAILY, "UTC", "skip")
        self.schedules.save(None, "save", "all", "06:00", DAILY, "UTC", "continue")
        self.assertEqual({name: row["online"] for name, row in self.rows().items()}, {
            "island-start-1000": None, "island-stop-2300": "skip", "ragnarok-start-1000": None, "ragnarok-stop-2300": "continue",
            "all-restart-0500": "skip", "all-save-0600": None})
        self.ctl.config["players"]["force_after_deadline"] = True  # the older setting still counts for a stop without a choice
        self.assertEqual(self.rows()["island-stop-2300"]["online"], "continue")
        self.assertEqual(self.rows()["all-restart-0500"]["online"], "skip")
        for bad in ("force", True, ""):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.schedules.save(None, "restart", "all", "05:00", DAILY, "UTC", bad)

    def test_console(self):
        said = []
        self.ctl.log = said.append
        self.assertTrue(self.schedules.command(["mode", "away", "7d"]))
        self.assertIn("Mode: away until 2027-01-11 12:00 UTC", said[-1])
        self.assertFalse(self.schedules.command(["list"]))
        with self.assertRaises(ValueError):
            self.schedules.command(["mode", "away", "long"])


if __name__ == "__main__":
    unittest.main()
