import copy
import unittest

import paths  # noqa: F401
from ark_recovery import CONFIRM_SECONDS, PAUSES, WINDOW_SECONDS, CrashRecovery
from ark_web import event_text
from test_controller import CONFIG, FakeApi, module

SID, START = "01234567", 1_700_000_000


class CrashApi(FakeApi):
    def __init__(self, case):
        super().__init__()
        self.case, self.history, self.error, self.asked, self.uptime, self.dies = case, [], None, 0, 0, False

    def resources(self, sid, *, timeout):
        return {"current_state": self.states[sid], "resources": {"uptime": self.uptime}}

    def power(self, sid, signal):
        super().power(sid, signal)
        self.uptime = 0
        self.history.append((f"server:power.{signal}", self.case.now()))
        if signal == "start" and self.dies:
            self.states[sid] = "offline"

    def power_history(self, sid):
        self.asked += 1
        if self.error:
            raise self.error
        return self.history


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.time = 0
        self.config = copy.deepcopy(CONFIG)
        self.config["health"] = {"enabled": True, "poll_interval_seconds": 30, "max_backoff_seconds": 60}
        self.config["servers"]["island"]["crash_restart"] = "on"
        self.api = CrashApi(self)
        self.api.states = dict.fromkeys(self.api.states, "offline")
        self.logs, self.events = [], []
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, clock=lambda: self.time, wall=self.now,
                                     sleep=lambda _: None, log=self.logs.append)
        self.ctl.event_sink = self.events.append
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.time, wall=self.now, event=lambda _: None)
        self.recovery = CrashRecovery(self.ctl, self.monitor)
        self.ctl.run("start", ["island"])
        self.api.states[SID] = "running"
        self.run_for(300)
        self.events.clear()
        self.api.events.clear()

    def now(self):
        return START + self.time

    def run_for(self, seconds):
        for _ in range(0, seconds, 10):
            self.time += 10
            self.api.uptime += 10_000
            self.monitor.poll_once()
            self.monitor.after_poll()

    def crash(self):
        self.api.states[SID] = "offline"

    def starts(self):
        return sum(event == ("start", SID) for event in self.api.events)

    def kinds(self):
        return [event["kind"] for event in self.events if event["kind"].startswith("map_")]

    def test_crash_is_started_again_once(self):
        self.crash()
        self.run_for(CONFIRM_SECONDS - 20)
        self.assertEqual((self.kinds(), self.starts()), ([], 0))
        self.assertEqual(self.recovery.note("island"), "Down; looking for the cause")
        self.run_for(120)
        self.assertEqual((self.kinds(), self.starts()), (["map_crashed"], 1))
        self.api.states[SID] = "running"
        self.run_for(1200)
        self.assertEqual((self.kinds(), self.starts(), self.recovery.note("island")), (["map_crashed"], 1, None))
        self.assertEqual(self.ctl.journal.recent(1)[0]["source"], "recovery")

    def test_stop_in_the_panel_is_respected(self):
        for event in ("server:power.stop", "server:power.kill", "server:reinstall"):
            with self.subTest(event=event):
                self.events.clear()
                self.api.states[SID] = "running"
                self.run_for(300)
                self.api.history.append((event, self.now()))
                self.crash()
                self.run_for(3600)
                self.assertEqual((self.kinds(), self.starts()), (["map_stopped_outside"], 0))
                self.assertEqual(self.recovery.note("island"), "Stopped in the panel")

    def test_stop_after_the_crash_is_respected(self):
        self.crash()
        self.run_for(200)
        self.api.history.append(("server:power.stop", self.now()))
        self.run_for(3600)
        self.assertEqual((self.kinds(), self.starts()), (["map_crashed", "map_stopped_outside"], 0))

    def test_normal_stop_without_log_entry(self):
        self.api.states[SID] = "stopping"  # for example a schedule of the panel itself
        self.run_for(40)
        self.crash()
        self.run_for(3600)
        self.assertEqual((self.kinds(), self.starts()), (["map_stopped_outside"], 0))

    def test_unknown_cause_never_starts(self):
        for error in (RuntimeError("API HTTP 403: activity"), module.TransientMetadataError("API HTTP 502: activity")):
            with self.subTest(error=str(error)):
                self.events.clear()
                self.api.states[SID] = "running"
                self.api.error = None
                self.run_for(300)
                self.api.error, self.api.asked = error, 0
                self.crash()
                self.run_for(3600)
                self.assertEqual((self.kinds(), self.starts()), (["map_restart_stopped"], 0))
                self.assertLess(self.api.asked, 30)
                self.assertTrue(any("Activity > Read" in line for line in self.logs))

    def test_short_panel_failure_only_delays(self):
        self.api.error = module.TransientMetadataError("API HTTP 502: activity")
        self.crash()
        self.run_for(400)
        self.assertEqual(self.starts(), 0)
        self.api.error = None
        self.run_for(120)
        self.assertEqual((self.kinds(), self.starts()), (["map_crashed"], 1))

    def test_attempts_are_limited(self):
        self.api.dies = True
        self.crash()
        times = []
        for _ in range(600):
            before = self.starts()
            self.run_for(10)
            if self.starts() > before:
                times.append(self.time)
        self.assertEqual(len(times), len(PAUSES))
        self.assertGreaterEqual(times[1] - times[0], PAUSES[1])
        self.assertGreaterEqual(times[2] - times[1], PAUSES[2])
        self.assertEqual(self.kinds().count("map_restart_stopped"), 1)
        self.assertIn("not started again", self.recovery.note("island"))
        # After the window it does not start on its own either; an operator does.
        self.run_for(WINDOW_SECONDS)
        self.assertEqual(self.starts(), len(PAUSES))
        self.ctl.run("start", ["island"], source="web")
        self.assertEqual(self.ctl.journal.recovery_starts("island", 0), [])

    def test_refused_start_counts_as_an_attempt(self):
        def refuse(sid, signal):
            self.api.events.append((signal, sid))
            raise RuntimeError("API HTTP 409: power")
        self.api.power = refuse
        self.crash()
        self.run_for(6000)
        self.assertEqual(len(self.ctl.journal.recovery_starts("island", 0)), len(PAUSES))
        self.assertEqual(self.kinds().count("map_restart_stopped"), 1)

    def test_only_reports_when_off(self):
        self.config["servers"]["island"]["crash_restart"] = "off"
        self.crash()
        self.run_for(3600)
        self.assertEqual((self.kinds(), self.starts(), self.recovery.note("island")), (["map_crashed"], 0, "Crashed"))

    def test_restart_by_the_panel_itself(self):
        self.api.uptime = 0  # crashed and started between two observations
        self.run_for(300)
        self.assertEqual((self.kinds(), self.starts()), (["map_crash_restarted"], 0))
        self.events.clear()
        self.crash()
        self.run_for(60)
        self.api.states[SID] = "running"
        self.api.uptime = 0
        self.run_for(300)
        self.assertEqual((self.kinds(), self.starts()), (["map_crash_restarted"], 0))
        self.events.clear()
        self.api.history.append(("server:power.restart", self.now()))
        self.api.uptime = 0
        self.run_for(300)
        self.assertEqual(self.kinds(), [])

    def test_own_actions_are_not_crashes(self):
        self.ctl.run("stop", ["island"])
        self.run_for(3600)
        self.ctl.run("start", ["island"])
        self.api.states[SID] = "running"
        self.run_for(600)
        self.ctl.run("restart", ["island"])
        self.api.states[SID] = "running"
        self.run_for(600)
        self.assertEqual((self.kinds(), self.starts()), ([], 2))

    def test_unknown_panel_state_is_not_offline(self):
        self.api.resources = lambda sid, timeout: (_ for _ in ()).throw(TimeoutError())
        self.run_for(3600)
        self.assertEqual((self.kinds(), self.starts()), ([], 0))

    def test_waits_while_actions_are_blocked(self):
        cases = {"update": lambda on: setattr(self.ctl, "update_until", self.time + 1e6 if on else None),
                 "countdown": lambda on: setattr(self.ctl, "manual_maintenance_pending", on),
                 "read-only": lambda on: setattr(self.ctl, "enabled", not on),
                 "journal": lambda on: setattr(self.ctl.journal, "failed", on)}
        self.crash()
        self.run_for(150)
        for name, block in cases.items():
            block(True)
            self.run_for(300)
            self.assertEqual(self.starts(), 0, name)
            block(False)
        self.monitor.stop_event.set()
        self.run_for(300)
        self.assertEqual(self.starts(), 0)
        self.monitor.stop_event.clear()
        self.run_for(60)
        self.assertEqual(self.starts(), 1)

    def test_a_new_controller_does_not_repeat_an_old_recovery(self):
        self.crash()
        self.run_for(60)
        ctl = module.Controller(self.config, self.api, rcon=self.api, clock=lambda: self.time, wall=self.now, log=self.logs.append,
                                sleep=lambda _: None, journal=self.ctl.journal)
        self.monitor = module.HealthMonitor(ctl, clock=lambda: self.time, wall=self.now, event=lambda _: None)
        CrashRecovery(ctl, self.monitor)
        self.run_for(3600)
        self.assertEqual(self.starts(), 0)

    def test_configuration(self):
        module.validate_config(self.config)
        for change in ({"crash_restart": "yes"}, {"crash_restart": True}):
            broken = copy.deepcopy(self.config)
            broken["servers"]["island"].update(change)
            with self.assertRaises(ValueError):
                module.validate_config(broken)
        self.config["health"]["enabled"] = False
        with self.assertRaisesRegex(ValueError, "health.enabled"):
            module.validate_config(self.config)

    def test_every_event_has_a_text(self):
        for kind in ("map_crashed", "map_crash_restarted", "map_stopped_outside", "map_restart_stopped"):
            self.assertIsNotNone(event_text({"kind": kind, "map": "island"}))

    def test_request(self):
        api = module.ApiClient("https://panel.example", "none")
        asked = []
        def call(sid, endpoint, **_):
            asked.append(endpoint)
            return {"data": [{"attributes": {"event": "server:power.stop", "timestamp": "2026-12-31T01:00:00+01:00"}}]}
        api.request = call
        self.assertEqual(api.power_history(SID), [("server:power.stop", 1798675200.0)])
        self.assertIn("sort=-timestamp", asked[0])


if __name__ == "__main__":
    unittest.main()
