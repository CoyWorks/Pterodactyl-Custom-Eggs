import copy
import pathlib
import tempfile
import unittest

import paths  # noqa: F401
from ark_join import JoinPage
from ark_maintenance import Scheduler
from ark_sleep import Sleep, sleep_minutes
from ark_web import event_text
from test_controller import CONFIG, module
from test_maintenance import FakeRcon

ISLAND, RAGNAROK = (CONFIG["servers"][name]["id"] for name in ("island", "ragnarok"))


class SleepTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, self.events, self.said = 10_000, [], []
        self.api = FakeRcon()
        config = copy.deepcopy(CONFIG)
        config.update(players={"enabled": True, "warnings_seconds": []}, health={"enabled": True})
        for number, spec in enumerate(config["servers"].values()):
            spec.update(rcon_host="172.18.0.1", rcon_port=27020 + number)
        config["servers"]["island"]["sleep_after_minutes"] = 30
        module.validate_config(config)
        self.ctl = module.Controller(config, self.api, rcon=self.api, log=self.said.append, sleep=lambda _: None, clock=lambda: self.now, wall=lambda: self.now)
        self.ctl.event_sink = self.events.append
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.now, event=lambda _: None)
        self.scheduler = Scheduler(self.ctl, pathlib.Path(folder.name) / "state.json", module.atomic_write, wall=lambda: self.now)
        test = self

        class Store:
            def change(self, edit):
                edit(test.ctl.config)
                module.validate_config(test.ctl.config)
        self.sleep = Sleep(self.ctl, self.monitor, self.scheduler, Store())

    def see(self, players, *, state="running", age=0, alias="island"):
        self.monitor.records[alias] = {"spec": self.ctl.servers[alias], "panel_state": state, "players": players, "players_time": self.now - age}

    def wait(self, minutes, players=0, **more):
        for _ in range(minutes):
            self.now += 60
            self.see(players, **more)
            self.sleep.tick()

    def signals(self):
        return [event[:2] for event in self.api.events if event[0] in ("stop", "start")]

    def test_empty_map_sleeps_and_wakes(self):
        self.wait(30)
        self.assertEqual(self.signals(), [])
        self.wait(1)
        self.assertEqual(self.signals(), [("stop", ISLAND)])
        self.assertIn("save", [event[0] for event in self.api.events])
        self.assertTrue(self.ctl.asleep("island"))
        self.assertIn("map_asleep", [event["kind"] for event in self.events])
        self.assertEqual([(row["map"], row["minutes"], row["asleep"]) for row in self.sleep.view()], [("island", 30, True), ("ragnarok", None, False)])
        self.sleep.show()
        self.ctl.run("start", ["island"])
        self.assertFalse(self.ctl.asleep("island"))
        self.api.states[ISLAND] = "running"
        self.wait(30)  # a full period again after a start
        self.assertEqual(self.signals(), [("stop", ISLAND), ("start", ISLAND)])

    def test_anything_uncertain_starts_the_time_again(self):
        for players, more in ((None, {}), (2, {}), (0, {"age": 400}), (0, {"state": "starting"}), (0, {"state": "unknown"})):
            with self.subTest(players=players, **more):
                self.wait(29)
                self.wait(1, players, **more)
                self.wait(29)
                self.assertEqual(self.signals(), [])
                self.wait(1, 1)

    def test_somebody_joins_at_the_last_moment(self):
        self.api.players["island"] = b"0. Player, 76561198000000001"
        self.wait(31)
        self.assertEqual(self.signals(), [])
        self.assertFalse(self.ctl.asleep("island"))
        self.wait(20)
        attempts = len([line for line in self.said if "saving and stopping" in line])
        self.assertEqual(attempts, 1)  # waits before the next attempt

    def test_held_back(self):
        self.ctl.config["scheduler"] = {"mode": {"name": "keep-on"}}
        self.wait(40)
        self.ctl.config["scheduler"] = {}
        self.scheduler.pending["x"] = {"names": ["island"], "schedule": {"action": "restart"}}
        self.wait(5)
        self.scheduler.pending.clear()
        self.ctl.manual_maintenance_pending = True
        self.wait(5)
        self.ctl.manual_maintenance_pending = False
        self.ctl.config["enabled"] = False
        self.ctl.enabled = False
        self.wait(5)
        self.assertEqual(self.signals(), [])

    def test_a_normal_stop_is_not_sleep(self):
        self.ctl.run("stop", ["ragnarok"])
        self.assertFalse(self.ctl.asleep("ragnarok"))
        self.wait(31)
        page = JoinPage(self.ctl, self.monitor, {"maps": {"island": "203.0.113.10:27015"}, "title": "x"})
        self.monitor.records["island"] = {"spec": self.ctl.servers["island"], "status": "offline", "sample_time": self.now}
        self.assertIn("Asleep", page.render().decode())
        self.assertNotIn("steam://connect", page.render().decode())

    def test_configuration(self):
        self.sleep.set("ragnarok", 60)
        self.assertEqual(self.ctl.servers["ragnarok"]["sleep_after_minutes"], 60)
        self.sleep.set("ragnarok", None)
        self.assertNotIn("sleep_after_minutes", self.ctl.servers["ragnarok"])
        for bad in (14, 1441, "30", True, 30.0, 0):
            with self.subTest(bad), self.assertRaises(ValueError):
                sleep_minutes({"sleep_after_minutes": bad})
        with self.assertRaises(ValueError):
            self.sleep.set("nowhere", 30)
        self.ctl.config["players"] = {}
        with self.assertRaisesRegex(ValueError, "sleep_after_minutes needs"):
            module.validate_config(self.ctl.config)
        spec = {}
        module.ConfigStore.apply_options(spec, ["sleep_after_minutes=45"])
        self.assertEqual(spec, {"sleep_after_minutes": 45})
        module.ConfigStore.apply_options(spec, ["sleep_after_minutes=-"])
        self.assertEqual(spec, {})
        self.assertIsNotNone(event_text({"kind": "map_asleep"}))


if __name__ == "__main__":
    unittest.main()
