import copy
import socket
import threading
import unittest

import paths
from test_controller import CONFIG, FakeApi, module


class HealthApi(FakeApi):
    def __init__(self):
        super().__init__()
        self.fail = False
        self.uptime = 3000
        self.calls = []
    def resources(self, sid, *, timeout):
        self.calls.append((sid, timeout))
        if self.fail:
            raise TimeoutError("simulated failure")
        return {"current_state": self.states[sid],
                "resources": {"memory_bytes": 1048576, "cpu_absolute": 42.5, "disk_bytes": 2097152, "uptime": self.uptime}}


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.time = 0
        self.config = copy.deepcopy(CONFIG)
        del self.config["servers"]["ragnarok"]
        self.spec = self.config["servers"]["island"]
        self.spec.update(query_host="127.0.0.1", query_port=27015)
        self.config["health"] = {"enabled": True, "poll_interval_seconds": 5, "max_backoff_seconds": 20,
                                 "stale_after_seconds": 30, "startup_grace_seconds": 15,
                                 "failure_threshold": 2, "recovery_threshold": 2}
        self.api = HealthApi()
        self.logs = []
        self.events = []
        self.probe_fails = False
        self.probe_calls = []
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, clock=lambda: self.time,
                                     sleep=lambda _: None, log=self.logs.append)
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.time, wall=lambda: 1700000000 + self.time,
                                            probe=self.probe, event=self.events.append)
    def probe(self, host, port, timeout):
        self.probe_calls.append((host, port, timeout))
        if self.probe_fails:
            raise TimeoutError("query failed")
        return {"players": 0, "max_players": 12}

    def poll(self, advance=0):
        self.time += advance
        self.monitor.poll_once()
        return self.monitor.records["island"]["status"]

    def kinds(self):
        return [event["kind"] for event in self.events]

    def test_a_restart_between_two_samples_gets_the_full_start_time(self):
        sid = self.spec["id"]
        self.api.states[sid] = "running"
        self.poll()
        self.assertEqual(self.poll(1000), "ready")
        self.api.states[sid], self.probe_fails = "starting", True
        self.assertEqual(self.poll(10), "starting")
        self.assertEqual(self.poll(10), "starting")
        self.assertEqual(self.poll(10), "degraded")  # this start really takes too long
        self.api.states[sid], self.probe_fails = "running", False
        self.assertEqual(self.poll(10), "ready")
        # The panel already says running again, but the game is still loading.
        self.api.uptime, self.probe_fails = 1000, True
        self.assertEqual(self.poll(1000), "starting")

    def test_a_map_started_by_somebody_else_is_expected_online(self):
        sid = self.spec["id"]
        self.api.states[sid] = "running"
        self.poll()
        self.ctl.record_intent("island", "offline")
        revisions = self.ctl.map_intent_versions(["island"])
        self.assertEqual(self.poll(100), "degraded")  # never went down: the stop is stuck
        self.api.states[sid] = "offline"
        self.assertEqual(self.poll(100), "offline")
        said = []
        self.ctl.event_sink = said.append
        self.api.states[sid] = "running"
        self.poll(100)
        self.assertEqual(self.poll(1), "ready")
        self.assertEqual([event["kind"] for event in said], ["map_started_outside"])
        self.assertEqual(self.ctl.journal.desired()[sid], "online")
        self.assertEqual(self.ctl.map_intent_versions(["island"]), revisions)
        self.api.states[sid] = "offline"
        self.assertEqual(self.poll(100), "unexpected-offline")

    def test_player_count_is_limited_and_never_blocks_health(self):
        calls = []
        def players(name, spec, *, timeout):
            calls.append(name)
            if len(calls) == 2:
                raise RuntimeError("RCON failed")
            return b"0. SECRETplayer, 76561198000000000"
        self.api.list_players = players
        self.poll()
        self.assertNotIn("players", self.monitor.records["island"])  # player check is off
        self.config["players"] = {"enabled": True}
        self.spec.update(rcon_host="10.0.0.5", rcon_port=27020)
        self.poll(5)
        record = self.monitor.records["island"]
        self.assertEqual((record["players"], len(calls)), (1, 1))
        self.assertNotIn("SECRET", str(record))
        self.poll(5)
        self.assertEqual((self.monitor.records["island"]["players"], len(calls)), (1, 1))
        self.assertEqual(self.poll(module.PLAYER_COUNT_SECONDS), "ready")
        self.assertEqual((self.monitor.records["island"]["players"], len(calls)), (None, 2))

    def test_ready_requires_probe_and_reports_metrics(self):
        self.assertEqual(self.poll(), "ready")
        self.monitor.status()
        self.assertIn("CPU=42.5%", self.logs[-2])
        self.assertIn("RAM=1.0 MiB", self.logs[-2])
        self.assertIn("uptime=3.0 s", self.logs[-2])
        self.assertEqual(self.api.events, [])

    def test_running_without_probe_is_unverified(self):
        self.spec.pop("query_host")
        self.spec.pop("query_port")
        self.assertEqual(self.poll(), "running-unverified")
        self.assertEqual(self.probe_calls, [])

    def test_startup_grace_then_failure(self):
        self.probe_fails = True
        self.assertEqual(self.poll(), "starting")
        self.assertEqual(self.poll(5), "starting")
        self.assertEqual(self.poll(10), "unreachable")
        self.assertNotIn("health_alert", self.kinds())
        self.assertEqual(self.poll(10), "unreachable")
        self.assertIn("health_alert", self.kinds())
        self.assertEqual(self.api.events, [])

    def test_ready_failure_not_hidden_by_grace(self):
        self.assertEqual(self.poll(), "ready")
        self.probe_fails = True
        self.assertEqual(self.poll(5), "unreachable")
        self.assertEqual(self.poll(10), "unreachable")

    def test_api_transient_does_not_restore_startup_grace_after_ready(self):
        self.assertEqual(self.poll(), "ready")
        self.api.fail = True
        self.assertEqual(self.poll(5), "unknown")
        self.api.fail = False
        self.probe_fails = True
        self.assertEqual(self.poll(10), "unreachable")

    def test_api_unavailable_backoff_and_debounced_recovery(self):
        self.assertEqual(self.poll(), "ready")
        self.api.fail = True
        self.assertEqual(self.poll(5), "unknown")
        self.assertEqual(self.monitor.records["island"]["metrics"], {})
        calls = len(self.api.calls)
        self.assertEqual(self.poll(1), "unknown")
        self.assertEqual(len(self.api.calls), calls)
        self.assertEqual(self.poll(9), "unknown")
        self.assertEqual(self.kinds().count("health_alert"), 1)
        self.api.fail = False
        self.assertEqual(self.poll(20), "ready")
        self.assertNotIn("health_recovered", self.kinds())
        self.assertEqual(self.poll(5), "ready")
        self.assertEqual(self.kinds().count("health_recovered"), 1)
        self.assertEqual(self.api.events, [])

    def test_expected_offline_and_unknown_offline(self):
        self.api.states["01234567"] = "offline"
        self.assertEqual(self.poll(), "offline-unclassified")
        self.ctl.record_intent("island", "offline")
        self.assertEqual(self.poll(), "offline")
        self.assertNotIn("health_alert", self.kinds())
        self.assertEqual(self.probe_calls, [])

    def test_power_operation_sets_intent_and_unexpected_offline(self):
        self.assertTrue(self.ctl.run_target("start", "island"))
        self.assertEqual(self.poll(), "ready")
        self.api.states["01234567"] = "offline"
        self.assertEqual(self.poll(5), "unexpected-offline")
        self.assertEqual(self.poll(15), "unexpected-offline")

    def test_failed_save_does_not_change_intent(self):
        self.api.fail_save = "01234567"
        self.assertFalse(self.ctl.run_target("stop", "all"))
        self.assertEqual(self.ctl.intent_snapshot()[1], {})
        self.assertEqual(self.poll(), "ready")

    def test_real_rcon_missing_configuration_blocks_stop_and_preserves_intent(self):
        self.ctl.rcon = module.RconClient(module.ROOT)
        self.assertFalse(self.ctl.run_target("stop", "all"))
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.ctl.intent_snapshot()[1], {})
        self.assertEqual(self.poll(), "ready")

    def test_successful_stop_is_not_an_alert(self):
        self.assertTrue(self.ctl.run_target("stop", "all"))
        self.assertEqual(self.poll(), "offline")
        self.assertEqual(self.probe_calls, [])
        self.assertNotIn("health_alert", self.kinds())

    def test_disabled_map_no_probe_or_alert(self):
        self.spec["enabled"] = False
        self.api.fail = True
        self.assertEqual(self.poll(), "disabled")
        self.assertEqual(self.probe_calls, [])
        self.assertNotIn("health_alert", self.kinds())

    def test_stale_status_hides_cached_metrics(self):
        self.poll()
        self.time += 31
        self.monitor.status()
        self.assertIn("stale", self.logs[-2])
        self.assertNotIn("42.5%", self.logs[-2])

    def test_disabled_monitor_no_network(self):
        self.config["health"]["enabled"] = False
        self.monitor.poll_once()
        self.assertEqual(self.api.calls, [])
        self.monitor.status()
        self.assertIn("disabled", self.logs[-1])

    def test_inflight_intent_change_discards_sample(self):
        def probe(*args):
            self.ctl.record_intent("island", "offline")
            return {}
        self.monitor.probe = probe
        self.monitor.poll_once()
        self.assertEqual(self.monitor.records, {})
        self.assertEqual(self.events, [])

    def test_invalid_health_config(self):
        self.config["health"]["poll_interval_seconds"] = True
        with self.assertRaises(ValueError):
            module.validate_config(self.config)


class QueryTests(unittest.TestCase):
    def response(self):
        return module.A2S_HEADER + b"I\x11Server\x00TheIsland\x00ark\x00ARK\x00\x01\x00\x02\x0c\x00dl\x00\x00version\x00"
    def test_valid_and_invalid_response(self):
        self.assertEqual(module.parse_a2s_info(self.response()), {"players": 2, "max_players": 12})
        for packet in (b"", b"\xfe\xff\xff\xff", self.response()[:20], module.A2S_HEADER+b"A1234"):
            with self.assertRaises(ValueError):
                module.parse_a2s_info(packet)
    def test_challenge_exchange_on_loopback(self):
        errors = []
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.settimeout(3)
            def respond():
                try:
                    data, addr = srv.recvfrom(1024)
                    self.assertEqual(data, module.A2S_REQUEST)
                    srv.sendto(module.A2S_HEADER + b"A1234", addr)
                    data, addr = srv.recvfrom(1024)
                    self.assertEqual(data, module.A2S_REQUEST+b"1234")
                    srv.sendto(self.response(), addr)
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=respond)
            thread.start()
            try:
                self.assertEqual(module.a2s_probe("127.0.0.1", srv.getsockname()[1], 2)["players"], 2)
            finally:
                thread.join(4)
            self.assertEqual(errors, [])
            self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
