import copy
import importlib.util
import pathlib
import tempfile
import unittest
from unittest.mock import patch

PATH = pathlib.Path(__file__).resolve().parents[1] / "controller.py"
spec = importlib.util.spec_from_file_location("controller", PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

CONFIG = {
    "enabled": True,
    "panel_url": "https://panel.example.invalid",
    "save_wait_seconds": 15,
    "servers": {
        "island": {"id": "01234567", "save_command": "saveworld"},
        "ragnarok": {"id": "89abcdef", "save_command": "saveworld"},
    },
}


class FakeApi:
    def __init__(self):
        self.states = {"01234567": "running", "89abcdef": "running"}
        self.events = []
        self.fail_save = None
        self.fail_stop = None

    def state(self, sid, *, timeout=15):
        return self.states[sid]

    def command(self, sid, command):
        self.events.append(("save", sid, command))
        if sid == self.fail_save:
            raise RuntimeError("Simulated save error")

    def save_world(self, name, spec, *, timeout):
        command = spec.get("save_command", "saveworld")
        if command.strip().lower() != "saveworld":
            raise RuntimeError("Unsupported save command")
        self.command(spec["id"], command)

    def power(self, sid, signal):
        self.events.append((signal, sid))
        if signal == "stop" and sid == self.fail_stop:
            raise RuntimeError("Simulated stop error")
        self.states[sid] = "offline" if signal == "stop" else "starting"


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(CONFIG)
        self.api = FakeApi()
        self.logs = []
        self.controller = module.Controller(
            self.config, self.api, rcon=self.api,
            sleep=lambda seconds: self.api.events.append(("wait", seconds)),
            log=self.logs.append,
        )
        self.names = list(self.config["servers"])

    def test_controller_survives_missing_web_modules(self):
        with patch.dict("sys.modules", {"ark_web": None}):
            self.assertIsNone(module.optional_web(self.controller, None, None))
        self.assertTrue(any("Web interface unavailable" in line for line in self.logs))

    def test_operation_events_name_their_source(self):
        events = []
        self.controller.event_sink = events.append
        self.controller.run_target("start", "all")
        self.controller.run_target("start", "all", source="autostart")
        self.controller.run("start", self.names, source="web")
        self.assertEqual([e["source"] for e in events if e["kind"] == "operation_completed"],
                         ["console", "autostart", "web"])

    def flaky_start(self, failures, *, accept=False):
        """Fail the first N start requests, optionally after the panel applied them."""
        power, left = self.api.power, [failures]
        def patched(sid, signal):
            if signal == "start" and sid == "01234567" and left[0]:
                left[0] -= 1
                if accept:
                    power(sid, signal)
                raise RuntimeError("API HTTP 502: power")
            power(sid, signal)
        self.api.power = patched

    def test_transient_start_error_is_retried(self):
        self.flaky_start(1)
        self.assertTrue(self.controller.run("restart", self.names))
        self.assertEqual(set(self.api.states.values()), {"starting"})
        self.assertEqual({v[0] for v in self.controller.intent_snapshot()[1].values()}, {"online"})

    def test_accepted_start_with_lost_response_is_not_sent_twice(self):
        self.flaky_start(1, accept=True)
        self.assertTrue(self.controller.run("restart", ["island"]))
        self.assertEqual([e[0] for e in self.api.events].count("start"), 1)

    def test_persistent_start_failure_reports_and_alerts(self):
        self.flaky_start(99)
        events = []
        self.controller.event_sink = events.append
        self.assertFalse(self.controller.run("restart", self.names))
        failed = [e for e in events if e["kind"] == "restart_failed"]
        self.assertEqual([e["maps"] for e in failed], [["island"]])
        self.assertEqual(self.api.states["89abcdef"], "starting")
        self.assertEqual(self.controller.intent_snapshot()[1]["01234567"][0], "online")

        clock, alerts = [0], []
        self.controller.config["health"] = {"enabled": True}
        self.api.resources = lambda sid, *, timeout=15: {"current_state": self.api.states[sid], "resources": {}}
        monitor = module.HealthMonitor(self.controller, clock=lambda: clock[0], event=alerts.append)
        for _ in range(20):
            clock[0] += 700
            monitor.poll_once()
        self.assertIn(("health_alert", "island", "unexpected-offline"),
                      [(e["kind"], e["map"], e["status"]) for e in alerts])

    def test_failed_coordinated_backup_reports_and_never_starts(self):
        self.config["backup"] = {"enabled": True, "coordinated_restart": True}
        events = []
        self.controller.event_sink = events.append
        with patch.object(self.controller.backup, "snapshot", return_value=False):
            self.assertFalse(self.controller.run("restart", self.names))
        self.assertNotIn("start", [e[0] for e in self.api.events])
        self.assertEqual([e["maps"] for e in events if e["kind"] == "restart_failed"], [self.names])
        self.assertEqual({v[0] for v in self.controller.intent_snapshot()[1].values()}, {"online"})

    def test_stop_saves_all_before_wait_and_stop(self):
        self.assertTrue(self.controller.run("stop", self.names))
        events = self.api.events
        self.assertEqual({e[0] for e in events[:2]}, {"save"})
        self.assertEqual({e[1] for e in events[:2]}, set(self.api.states))
        self.assertEqual(events[2], ("wait", 15))
        self.assertEqual([e[0] for e in events[3:]], ["stop", "stop"])
        self.assertEqual(set(self.api.states.values()), {"offline"})

    def test_restart_stops_all_before_starting_any(self):
        self.assertTrue(self.controller.run("restart", self.names))
        self.assertEqual([e[0] for e in self.api.events],
                         ["save", "save", "wait", "stop", "stop", "start", "start"])

    def test_failed_save_blocks_all_stop_signals(self):
        self.api.fail_save = "89abcdef"
        self.assertFalse(self.controller.run("stop", self.names))
        self.assertTrue(all(e[0] == "save" for e in self.api.events))

    def test_failed_save_blocks_restart(self):
        self.api.fail_save = "01234567"
        self.assertFalse(self.controller.run("restart", self.names))
        self.assertTrue(all(e[0] == "save" for e in self.api.events))

    def test_failed_stop_blocks_restart(self):
        self.api.fail_stop = "89abcdef"
        self.assertFalse(self.controller.run("restart", self.names))
        self.assertNotIn("start", [e[0] for e in self.api.events])

    def test_offline_server_is_not_saved(self):
        self.api.states["89abcdef"] = "offline"
        self.assertTrue(self.controller.run("stop", self.names))
        self.assertNotIn("89abcdef", [e[1] for e in self.api.events if e[0] in ("save", "stop")])

    def test_starting_state_aborts_before_mutations(self):
        self.api.states["89abcdef"] = "starting"
        self.assertFalse(self.controller.run("stop", self.names))
        self.assertEqual(self.api.events, [])

    def test_read_only_blocks_mutations(self):
        self.controller.enabled = False
        for action in ("stop", "start", "restart", "save"):
            self.assertFalse(self.controller.run(action, self.names))
        self.assertTrue(self.controller.run("status", self.names))
        self.assertEqual(self.api.events, [])

    def test_single_map_isolation(self):
        self.assertTrue(self.controller.run("stop", ["island"]))
        self.assertEqual(self.api.events, [
            ("save", "01234567", "saveworld"), ("wait", 15), ("stop", "01234567")
        ])

    def test_start_skips_running_maps(self):
        self.assertTrue(self.controller.run("start", self.names))
        self.assertEqual(self.api.events, [])

    def test_non_ark_save_command_fails_closed(self):
        self.config["servers"]["ragnarok"]["save_command"] = "save-all"
        self.assertFalse(self.controller.run("save", ["ragnarok"]))
        self.assertEqual(self.api.events, [])

    def test_offline_wait_retries_transient_error(self):
        now = [0]
        self.controller.clock = lambda: now[0]
        self.controller.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        original = self.api.state
        failed = set()
        def state(sid, *, timeout=15):
            if self.api.states[sid] == "offline" and sid not in failed:
                failed.add(sid)
                raise RuntimeError("API HTTP 502")
            return original(sid)
        self.api.state = state
        self.assertTrue(self.controller.run("restart", self.names))
        self.assertEqual(failed, set(self.api.states))
        self.assertEqual([e[0] for e in self.api.events].count("start"), 2)

    def test_offline_wait_persistent_error_reports_aborted_outage(self):
        self.config["stop_timeout_seconds"] = 10
        now = [0]
        self.controller.clock = lambda: now[0]
        self.controller.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        original = self.api.state
        def state(sid, *, timeout=15):
            if self.api.states[sid] == "offline":
                self.assertGreater(timeout, 0)
                raise RuntimeError("API unavailable")
            return original(sid)
        self.api.state = state
        self.assertFalse(self.controller.run("restart", ["island"]))
        self.assertEqual(now[0], 25)  # initial save delay plus stop timeout
        self.assertNotIn("start", [e[0] for e in self.api.events])
        self.assertEqual(self.controller.intent_snapshot()[1]["01234567"][0], "online")
        self.assertTrue(any("restart_failed" in line for line in self.logs))

    def test_final_save_after_backup_before_any_stop(self):
        self.config["backup"] = {"enabled": True, "policy": "required"}
        def snapshot(*a, **k):
            self.api.events.append(("backup",))
            return True
        with patch.object(self.controller.backup, "snapshot", side_effect=snapshot):
            self.assertTrue(self.controller.run("stop", self.names))
        self.assertEqual([e[0] for e in self.api.events],
                         ["save", "save", "wait", "backup", "save", "save", "stop", "stop"])

    def test_final_save_failure_blocks_every_stop(self):
        self.config["backup"] = {"enabled": True, "policy": "best-effort"}
        def snapshot(*a, **k):
            self.api.fail_save = "89abcdef"
            return False
        with patch.object(self.controller.backup, "snapshot", side_effect=snapshot):
            self.assertFalse(self.controller.run("restart", self.names, force_players=True))
        self.assertNotIn("stop", [e[0] for e in self.api.events])
        self.assertNotIn("start", [e[0] for e in self.api.events])

    def test_coordinated_restart_includes_offline_disabled_peer(self):
        self.config["backup"] = {"enabled": True, "coordinated_restart": True}
        self.config["servers"]["ragnarok"]["enabled"] = False
        self.api.states["89abcdef"] = "offline"
        with patch.object(self.controller.backup, "snapshot", return_value=True) as snapshot:
            self.assertTrue(self.controller.run_target("restart", "all"))
        snapshot.assert_called_once_with(self.names, mode="coordinated", include_cluster=True)
        self.assertFalse(any(e[1] == "89abcdef" for e in self.api.events if e[0] in ("stop", "start", "save")))

    def test_coordinated_restart_refuses_unselected_running_peer(self):
        self.config["backup"] = {"enabled": True, "coordinated_restart": True}
        self.config["servers"]["ragnarok"]["enabled"] = False
        with patch.object(self.controller.backup, "snapshot") as snapshot:
            self.assertFalse(self.controller.run_target("restart", "all"))
        snapshot.assert_not_called()
        self.assertEqual(self.api.events, [])
        self.assertTrue(any("backup_failed" in line for line in self.logs))

    def test_coordinated_restart_keeps_previously_offline_unselected_peer_offline(self):
        self.config["backup"] = {"enabled": True, "coordinated_restart": True}
        self.api.states["89abcdef"] = "offline"
        with patch.object(self.controller.backup, "snapshot", return_value=True) as snapshot:
            self.assertTrue(self.controller.run("restart", ["island"]))
        snapshot.assert_called_once_with(self.names, mode="coordinated", include_cluster=True)
        self.assertEqual(self.api.states["89abcdef"], "offline")

    def test_validation_duplicate_ids(self):
        self.config["servers"]["ragnarok"]["id"] = "01234567"
        with self.assertRaises(ValueError):
            module.validate_config(self.config)

    def test_validation_rejects_bad_delay(self):
        self.config["save_wait_seconds"] = -1
        with self.assertRaises(ValueError):
            module.validate_config(self.config)

    def test_https_origin_required(self):
        for url in ("http://panel.example.invalid", "https://user:pass@example.invalid",
                    "https://panel.example.invalid/api", "https://panel.example.invalid/?x=1"):
            with self.assertRaises(ValueError):
                module.ApiClient(url, pathlib.Path("api.key"))


if __name__ == "__main__":
    unittest.main()
