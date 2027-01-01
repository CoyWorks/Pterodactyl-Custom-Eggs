import copy
import datetime as dt
import json
import pathlib
import tempfile
import threading
import unittest
from types import SimpleNamespace

import paths
from test_controller import CONFIG, FakeApi, module
from ark_maintenance import Scheduler, announcement_text, count_players, next_run, parse_delay


class FakeRcon(FakeApi):
    def __init__(self):
        super().__init__()
        self.players = {}
        self.warnings = []
        self.fail_warning = None
    def list_players(self, name, spec, *, timeout):
        return self.players.get(name, b"No Players Connected")
    def announce(self, name, spec, message, *, timeout):
        if self.fail_warning == name:
            raise RuntimeError("Simulated broadcast failure")
        self.warnings.append((name, message))
    def make_day(self, name, spec):
        if self.fail_warning == name:
            raise RuntimeError("Simulated failure")
        self.events.append(("day", spec["id"]))
        return [("ce stoprain", "")]
    def broadcast(self, name, spec, seconds, *, timeout):
        if self.fail_warning == name:
            raise RuntimeError("Simulated broadcast failure")
        self.warnings.append((name, seconds))


class DelayedForceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 100.0
        self.config = copy.deepcopy(CONFIG)
        self.config["players"] = {"enabled": True, "warnings_seconds": [10, 5],
                                  "manual_force_delay_seconds": 20}
        self.api = FakeRcon()
        self.logs = []
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, log=self.logs.append,
                                     sleep=lambda _: None, clock=lambda: self.now)
        self.path = pathlib.Path(self.temp.name) / "journal.json"
        self.scheduler = Scheduler(self.ctl, self.path, module.atomic_write)

    def advance(self, seconds):
        self.now += seconds
        self.scheduler.tick()

    def test_announcement_reaches_only_running_maps(self):
        events = []
        self.ctl.event_sink = events.append
        self.api.states["89abcdef"] = "offline"
        self.assertTrue(self.ctl.announce(["island", "ragnarok"], "Hi", source="web"))
        self.assertEqual(self.api.warnings, [("island", "Hi")])
        self.assertEqual([(e["kind"], e["maps"], e["source"]) for e in events], [("announcement_sent", ["island"], "web")])
        self.assertEqual(self.api.events, [])  # no saves or power signals

    def test_day_reaches_only_running_maps(self):
        events = []
        self.ctl.event_sink = events.append
        self.api.states["89abcdef"] = "offline"
        self.assertTrue(self.ctl.make_day(["island", "ragnarok"], source="web"))
        self.assertEqual(self.api.events, [("day", self.ctl.sid("island"))])  # no saves or power signals
        self.assertEqual([(e["kind"], e["maps"]) for e in events], [("day_set", ["island"])])
        self.assertFalse(self.ctl.make_day(["ragnarok"]))
        self.api.fail_warning = "island"
        self.assertFalse(self.ctl.make_day(["island"]))
        self.assertEqual(events[-1]["kind"], "day_failed")
        self.ctl.enabled = False
        self.assertFalse(self.ctl.make_day(["island"]))

    def test_announcement_failures_are_reported(self):
        events = []
        self.ctl.event_sink = events.append
        self.api.fail_warning = "island"
        self.assertFalse(self.ctl.announce(["island", "ragnarok"], "Hi"))
        self.assertEqual([(e["kind"], e["maps"]) for e in events],
                         [("announcement_sent", ["ragnarok"]), ("announcement_failed", ["island"])])
        self.api.states = dict.fromkeys(self.api.states, "offline")
        self.assertFalse(self.ctl.announce(["island"], "Hi"))
        self.ctl.enabled = False
        self.assertFalse(self.ctl.announce(["ragnarok"], "Hi"))
        self.assertEqual(self.api.warnings, [("ragnarok", "Hi")])

    def test_announcement_text_rejects_unsafe_input(self):
        self.assertEqual(announcement_text(" Onderhoud  om 20:00, \u00e9\u00e9n uur\n"), "Onderhoud om 20:00, een uur")
        self.assertEqual(announcement_text("x" * 200), "x" * 200)
        for bad in (None, 5, "", "   ", "x" * 201, "a\nDoExit", "a\rDoExit", "a\x00b", "a\u2028b", "a\u202eb",
                    "a | DoExit", "a \uff5c DoExit", "hi \U0001f996"):
            with self.subTest(bad), self.assertRaises(ValueError):
                announcement_text(bad)

    def test_force_countdown_remains_pending_when_occupied_then_restarts(self):
        self.api.players = {"island": b"0. Player, 123", "ragnarok": b"unknown"}
        self.assertTrue(self.scheduler.queue_manual("restart", "all"))
        self.assertEqual(len(self.api.warnings), 2)
        self.advance(10)
        self.advance(5)
        self.assertEqual(self.api.events, [])
        self.assertCountEqual([w[1] for w in self.api.warnings], [20, 20, 10, 10, 5, 5])
        self.advance(5)
        self.assertEqual([e[0] for e in self.api.events], ["save", "save", "stop", "stop", "start", "start"])
        self.assertIsNone(self.scheduler.manual.job)
        self.assertFalse(self.ctl.manual_maintenance_pending)
        self.advance(60)
        self.assertEqual(len(self.api.events), 6)

    def test_player_joins_during_forced_countdown_and_events_are_correlated(self):
        events = []
        self.ctl.event_sink = events.append
        self.assertTrue(self.scheduler.queue_manual("stop", "island", 20))
        self.api.players["island"] = b"0. Player, epicid"
        self.advance(10)
        self.api.players["island"] = b"unrecognized reply"
        self.advance(5)
        self.assertEqual(self.api.events, [])
        self.advance(5)
        self.assertEqual(self.api.events, [("save", "01234567", "saveworld"), ("stop", "01234567")])
        manual_events = [e for e in events if e["kind"].startswith("maintenance_")]
        self.assertEqual([e["kind"] for e in manual_events],
                         ["maintenance_warning", "maintenance_countdown", "maintenance_warning",
                          "maintenance_warning", "maintenance_completed"])
        self.assertEqual(len({e["maintenance_id"] for e in manual_events}), 1)
        self.assertTrue(all(e["action"] == "stop" and e["maps"] == ["island"] for e in manual_events))

    def test_cancelled_and_failed_jobs_emit_distinct_events(self):
        events = []
        self.ctl.event_sink = events.append
        self.scheduler.queue_manual("restart", "all", 20)
        self.scheduler.manual.cancel()
        self.scheduler.queue_manual("restart", "all", 20)
        self.api.fail_warning = "island"
        self.advance(10)
        cancellations = [e for e in events if e["kind"] == "maintenance_cancelled"]
        failures = [e for e in events if e["kind"] == "maintenance_failed"]
        self.assertEqual(len(cancellations), 1)
        self.assertEqual(len(failures), 1)
        self.assertNotEqual(cancellations[0]["maintenance_id"], failures[0]["maintenance_id"])
        failed_warning = next(e for e in events if e["kind"] == "maintenance_warning" and not e["broadcast_ok"])
        self.assertEqual(failed_warning["maintenance_id"], failures[0]["maintenance_id"])
        self.assertEqual(self.api.events, [])

    def test_countdown_for_the_dashboard(self):
        sources = []
        self.ctl.event_sink = lambda event: sources.append((event["kind"], event.get("source")))
        self.assertIsNone(self.scheduler.countdown())
        self.assertTrue(self.scheduler.queue_manual("restart", "all", 20, names=["ragnarok"], source="web"))
        left = self.scheduler.countdown()
        self.assertEqual(left, {"action": "restart", "maps": ["ragnarok"], "seconds": 20})
        self.advance(10)
        self.assertEqual(self.scheduler.countdown()["seconds"], 10)
        self.advance(5)
        self.advance(5)
        self.assertEqual([e[1] for e in self.api.events], ["89abcdef"] * 3)  # only the given map
        self.assertIn(("operation_completed", "web"), sources)
        self.assertIsNone(self.scheduler.countdown())

    def test_cancel_tells_the_players_and_can_be_too_late(self):
        self.assertFalse(self.scheduler.cancel_manual())
        self.scheduler.queue_manual("stop", "island", 20)
        self.assertTrue(self.scheduler.cancel_manual())
        self.assertEqual(self.api.warnings[-1], ("island", "The announced maintenance is cancelled."))
        self.advance(30)
        self.assertEqual(self.api.events, [])
        self.scheduler.queue_manual("stop", "island", 20)
        self.ctl.lock = SimpleNamespace(acquire=lambda **_: False)
        with self.assertRaisesRegex(ValueError, "Too late"):
            self.scheduler.cancel_manual()

    def test_cancel_and_conflicting_operations(self):
        self.scheduler.queue_manual("stop", "island", 20)
        with self.assertRaises(ValueError):
            self.scheduler.queue_manual("restart", "all", 20)
        for action in ("stop", "restart", "start", "save", "backup"):
            self.assertFalse(self.ctl.run_target(action, "ragnarok", force_players=True))
        self.assertTrue(self.ctl.run_target("status", "all"))
        raw = json.dumps(self.config).encode()
        config_path = pathlib.Path(self.temp.name) / "controller.json"
        config_path.write_bytes(raw)
        store = module.ConfigStore(config_path, self.ctl, raw)
        with self.assertRaises(RuntimeError):
            store.change(lambda c: c.update(enabled=False))
        with self.assertRaises(RuntimeError):
            store.reload()
        self.assertEqual(config_path.read_bytes(), raw)
        self.scheduler.manual.show()
        self.assertTrue(any("20s remaining" in line for line in self.logs))
        self.assertTrue(self.scheduler.manual.cancel())
        self.advance(30)
        self.assertEqual(self.api.events, [])

    def test_manual_stop_bypasses_presence_but_not_failed_save(self):
        self.api.players["island"] = b"0. Player, epicid"
        self.scheduler.queue_manual("stop", "all", 1)
        self.api.fail_save = "01234567"
        self.advance(1)
        self.assertTrue(self.api.events)
        self.assertTrue(all(e[0] == "save" for e in self.api.events))
        self.assertFalse(self.ctl.manual_maintenance_pending)

    def test_required_backup_and_file_verification_not_bypassed(self):
        self.config["backup"] = {"enabled": True, "policy": "required"}
        self.ctl.backup.snapshot = lambda *a, **k: False
        self.scheduler.queue_manual("restart", "all", 1)
        self.advance(1)
        self.assertTrue(self.api.events)
        self.assertTrue(all(e[0] == "save" for e in self.api.events))
        self.api.events.clear()
        self.config["servers"]["island"]["save_verification"] = {
            "enabled": True, "method": "pterodactyl", "file": "ShooterGame/Saved/SavedArks/TheIsland.ark"}
        self.scheduler.queue_manual("stop", "all", 1)
        self.advance(1)
        self.assertNotIn("stop", [e[0] for e in self.api.events])

    def test_broadcast_failure_at_start_and_milestone(self):
        self.api.fail_warning = "island"
        self.assertFalse(self.scheduler.queue_manual("restart", "all", 20))
        self.assertIsNone(self.scheduler.manual.job)
        self.api.fail_warning = None
        self.scheduler.queue_manual("restart", "all", 20)
        self.api.fail_warning = "ragnarok"
        self.advance(10)
        self.assertIsNone(self.scheduler.manual.job)
        self.advance(10)
        self.assertEqual(self.api.events, [])

    def test_missed_warning_aborts(self):
        self.scheduler.queue_manual("restart", "all", 20)
        self.advance(21)
        self.assertEqual(self.api.events, [])
        self.assertIsNone(self.scheduler.manual.job)

    def test_slow_warning_exchange_preserves_advertised_time(self):
        self.scheduler.queue_manual("stop", "island", 20)
        original = self.api.broadcast
        def delayed(*args, **kwargs):
            original(*args, **kwargs)
            self.now += 3
        self.api.broadcast = delayed
        self.advance(10)
        self.advance(5)
        self.advance(2)
        self.assertEqual(self.api.events, [])
        self.advance(3)
        self.assertEqual([e[0] for e in self.api.events], ["save", "stop"])

    def test_configuration_state_or_intent_change_aborts(self):
        self.scheduler.queue_manual("stop", "all", 1)
        self.config["save_wait_seconds"] = 20
        self.advance(1)
        self.scheduler.queue_manual("stop", "all", 1)
        self.api.states["89abcdef"] = "offline"
        self.advance(1)
        self.api.states["89abcdef"] = "running"
        self.scheduler.queue_manual("stop", "all", 1)
        self.ctl.record_intent("island", "online")
        self.advance(1)
        self.assertEqual(self.api.events, [])

    def test_due_calendar_job_is_skipped_during_manual_countdown(self):
        wall = dt.datetime(2026, 12, 26, 5, 0, tzinfo=dt.timezone.utc).timestamp()
        self.scheduler.wall = lambda: wall
        self.config["scheduler"] = {"enabled": True, "schedules": [
            {"name": "job", "action": "save", "target": "all", "time": "05:00", "timezone": "UTC", "days": [6]}]}
        self.scheduler.queue_manual("stop", "island", 1)
        self.advance(1)
        self.assertEqual(self.scheduler.history["job:2026-12-26:05:00"]["status"], "skipped")
        self.assertEqual(self.api.events, [("save", "01234567", "saveworld"), ("stop", "01234567")])
        self.advance(1)
        self.assertEqual(len(self.api.events), 2)

    def test_existing_scheduled_job_prevents_manual_countdown(self):
        self.scheduler.pending["existing"] = {}
        with self.assertRaises(ValueError):
            self.scheduler.queue_manual("stop", "island", 1)
        self.assertEqual(self.api.warnings, [])

    def test_pending_not_replayed_by_new_controller(self):
        self.scheduler.queue_manual("restart", "all", 20)
        # A fresh process has no in-memory reservation or timer.
        replacement = module.Controller(copy.deepcopy(self.config), self.api, rcon=self.api,
                                        sleep=lambda _: None, clock=lambda: self.now)
        restarted = Scheduler(replacement, self.path, module.atomic_write)
        self.now += 60
        restarted.tick()
        self.assertEqual(self.api.events, [])
        self.assertIsNone(restarted.manual.job)

    def test_readonly_and_disabled_or_offline_target(self):
        self.ctl.enabled = False
        with self.assertRaises(ValueError):
            self.scheduler.queue_manual("stop", "all", 1)
        self.ctl.enabled = True
        self.config["servers"]["island"]["enabled"] = False
        with self.assertRaises(ValueError):
            self.scheduler.queue_manual("stop", "all", 1)
        self.config["servers"]["island"]["enabled"] = True
        self.api.states["89abcdef"] = "offline"
        with self.assertRaises(ValueError):
            self.scheduler.queue_manual("stop", "all", 1)

    def test_parse_delay(self):
        self.assertEqual(parse_delay("5m"), 300)
        self.assertEqual(parse_delay("3600s"), 3600)
        for value in ("0s", "-1m", "61m", "3601s", "1.5m", "5", "1h"):
            with self.assertRaises(ValueError):
                parse_delay(value)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = dt.datetime(2026, 12, 26, 5, 0, tzinfo=dt.timezone.utc).timestamp()
        self.config = copy.deepcopy(CONFIG)
        self.config["players"] = {"enabled": True, "warnings_seconds": [], "probe_interval_seconds": 1,
                                  "max_defer_seconds": 60}
        self.config["scheduler"] = {"enabled": True, "schedules": [
            {"name":"job","action":"restart","target":"all","time":"05:00","timezone":"UTC","days":[6]}]}
        self.api = FakeRcon()
        self.logs = []
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, log=self.logs.append,
                                     sleep=lambda _: None, wall=lambda: self.now)
        self.path = pathlib.Path(self.temp.name) / "journal.json"
        self.scheduler = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)

    def test_explicit_empty_only(self):
        self.assertEqual(count_players(b"No Players Connected"), 0)
        self.assertEqual(count_players(b"0. Player A, 123\n1. Player B, epicid"), 2)
        for text in (b"", b"error", b"No Players", b"0", b"broken line", b"\xff"):
            self.assertIsNone(count_players(text))

    def test_player_present_and_unknown_block_manual_stop(self):
        for reply in (b"0. Player, 123", b"unknown"):
            self.api.players["island"] = reply
            self.assertFalse(self.ctl.run_target("stop", "all"))
        self.assertEqual(self.api.events, [])

    def test_force_bypasses_players_not_save_failure(self):
        self.api.players["ragnarok"] = b"0. Player, 123"
        self.api.fail_save = "01234567"
        self.assertFalse(self.ctl.run_target("restart", "all", force_players=True))
        self.assertNotIn("stop", [e[0] for e in self.api.events])

    def test_player_rejoins_during_save_wait_blocks_stop(self):
        self.ctl.sleep = lambda _: self.api.players.update(island=b"0. Player, 123")
        self.assertFalse(self.ctl.run_target("stop", "all"))
        self.assertTrue(all(e[0] == "save" for e in self.api.events))

    def test_once_and_no_replay_after_restart(self):
        self.scheduler.tick()
        self.assertEqual([e[0] for e in self.api.events].count("start"), 2)
        original = list(self.api.events)
        self.scheduler.tick()
        restarted = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)
        restarted.tick()
        self.assertEqual(self.api.events, original)

    def test_occupied_defers_then_runs_when_empty(self):
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "deferred")
        self.now += 5
        self.api.players["island"] = b"No Players Connected"
        self.scheduler.tick()
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "completed")

    def test_pending_restart_skipped_on_controller_restart(self):
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.api.players.clear()
        restarted = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)
        restarted.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(restarted.history.values()))["status"], "skipped")

    def test_skip_at_deadline_without_force(self):
        self.config["scheduler"]["schedules"][0]["when_online"] = "skip"
        self.api.players["island"] = b"bad reply"
        self.scheduler.tick()
        self.now += 61
        self.scheduler.tick()
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "skipped")
        self.assertEqual(self.api.events, [])

    def test_countdown_and_returning_player(self):
        self.config["players"]["warnings_seconds"] = [5, 1]
        self.scheduler.tick()
        self.assertEqual(len(self.api.warnings), 2)
        self.now += 4
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "deferred")

    def test_offline_map_not_started_by_scheduled_restart(self):
        self.api.states["89abcdef"] = "offline"
        self.scheduler.tick()
        self.assertNotIn("89abcdef", [event[1] for event in self.api.events])
        self.assertEqual(self.api.states["89abcdef"], "offline")

    def test_scheduler_disabled_in_readonly_mode(self):
        self.ctl.enabled = False
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.scheduler.history, {})

    def test_required_backup_failure_prevents_stops(self):
        self.config["backup"] = {"enabled": True, "policy": "required"}
        self.ctl.backup.snapshot = lambda *a, **k: False
        self.assertFalse(self.ctl.run_target("restart", "all"))
        self.assertTrue(all(e[0] == "save" for e in self.api.events))

    def test_coordinated_backup_failure_blocks_restart(self):
        self.config["backup"] = {"enabled": True, "coordinated_restart": True}
        self.ctl.backup.snapshot = lambda *a, **k: False
        self.assertFalse(self.ctl.run_target("restart", "all"))
        self.assertEqual(set(self.api.states.values()), {"offline"})

    def test_preview_read_only_with_targets_and_policy(self):
        before = list(self.api.events)
        self.scheduler.show()
        self.assertEqual(self.api.events, before)
        self.assertFalse(self.path.exists())
        self.assertTrue(any("timezone=UTC" in line and "island" in line for line in self.logs))
        self.assertTrue(any("policy=defer" in line for line in self.logs))

    def test_manual_power_intent_cancels_pending_restart(self):
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.assertTrue(self.ctl.run_target("start", "island"))
        self.api.players.clear()
        self.now += 2
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "skipped")

    def test_group_change_cancels_pending_restart(self):
        self.config["groups"] = {"cluster": ["island", "ragnarok"]}
        self.config["scheduler"]["schedules"][0]["target"] = "cluster"
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.config["groups"]["cluster"] = ["ragnarok"]
        self.api.players.clear()
        self.now += 2
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "skipped")

    def test_stale_presence_refreshes_before_probe_interval(self):
        self.config["players"].update(probe_interval_seconds=60, max_sample_age_seconds=2, warnings_seconds=[10])
        self.scheduler.tick()
        self.api.players["island"] = b"0. Player, 123"
        self.now += 3
        self.scheduler.tick()
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "deferred")
        self.assertEqual(self.api.events, [])

    def add_schedule(self, name, action, target):
        self.config["scheduler"]["schedules"].append({
            "name": name, "action": action, "target": target,
            "time": "05:00", "timezone": "UTC", "days": [6]})

    def test_simultaneous_disjoint_restarts_both_complete(self):
        self.config["scheduler"]["schedules"][0]["target"] = "island"
        self.add_schedule("second", "restart", "ragnarok")
        self.scheduler.tick()
        self.assertEqual([e[0] for e in self.api.events].count("start"), 2)
        self.assertEqual([v["status"] for v in self.scheduler.history.values()], ["completed", "completed"])

    def test_all_due_claimed_before_long_job(self):
        self.config["scheduler"]["schedules"][0].update(action="backup", target="island")
        self.config["backup"] = {"enabled": True}
        self.add_schedule("second", "save", "ragnarok")
        def backup(*a, **k):
            journal = json.loads(self.path.read_text())["history"]
            self.assertEqual(len(journal), 2)
            self.assertTrue(all(v["status"] == "claimed" for v in journal.values()))
            self.now += 90
            return True
        self.ctl.backup.snapshot = backup
        self.scheduler.tick()
        self.assertEqual([v["status"] for v in self.scheduler.history.values()], ["completed", "completed"])
        self.assertIn(("save", "89abcdef", "saveworld"), self.api.events)

    def test_older_pending_does_not_hide_new_minute(self):
        self.config["players"]["warnings_seconds"] = [5]
        self.config["scheduler"]["schedules"][0]["target"] = "island"
        self.add_schedule("second", "save", "ragnarok")
        self.config["scheduler"]["schedules"][1]["time"] = "05:01"
        self.scheduler.tick()
        self.now += 60
        self.ctl.sleep = lambda _: setattr(self, "now", self.now + 90)
        self.scheduler.tick()
        self.assertEqual([v["status"] for v in self.scheduler.history.values()], ["completed", "completed"])

    def test_overlapping_power_jobs_skip_later_whole_selection(self):
        self.config["scheduler"]["schedules"][0]["target"] = "island"
        self.add_schedule("second", "restart", "all")
        self.scheduler.tick()
        self.assertEqual([e[0] for e in self.api.events].count("start"), 1)
        self.assertEqual(self.scheduler.history["second:2026-12-26:05:00"]["status"], "skipped")
        self.assertIn("overlapping", self.scheduler.history["second:2026-12-26:05:00"]["reason"])

    def test_pending_disjoint_manual_power_does_not_cancel(self):
        self.config["scheduler"]["schedules"][0]["target"] = "island"
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.ctl.run_target("start", "ragnarok")
        self.api.players.clear()
        self.now += 2
        self.scheduler.tick()
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "completed")

    def test_pending_older_power_reserves_overlap_next_minute(self):
        self.config["scheduler"]["schedules"][0]["target"] = "island"
        self.config["players"]["warnings_seconds"] = [120]
        self.add_schedule("second", "start", "island")
        self.config["scheduler"]["schedules"][1]["time"] = "05:01"
        self.scheduler.tick()
        self.now += 60
        self.scheduler.tick()
        self.assertEqual(self.scheduler.history["second:2026-12-26:05:01"]["status"], "skipped")
        self.assertEqual(self.scheduler.history["job:2026-12-26:05:00"]["status"], "countdown")

    def test_explicit_force_after_deadline(self):
        self.config["players"]["force_after_deadline"] = True
        self.api.players["island"] = b"0. Player, 123"
        self.scheduler.tick()
        self.now += 61
        self.scheduler.tick()
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "completed")
        self.assertEqual([e[0] for e in self.api.events].count("start"), 2)

    def test_schedule_disable_cancels_pending(self):
        self.config["players"]["warnings_seconds"] = [5]
        self.scheduler.tick()
        self.config["scheduler"]["schedules"][0]["enabled"] = False
        self.now += 6
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])
        self.assertEqual(next(iter(self.scheduler.history.values()))["status"], "skipped")

    def test_bad_journal_refuses_schedule(self):
        self.path.write_text("{", encoding="utf-8")
        restarted = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)
        restarted.tick()
        self.assertTrue(restarted.failed)
        self.assertEqual(self.api.events, [])

    def test_missed_minute_never_replayed(self):
        self.now += 60
        self.scheduler.tick()
        self.assertEqual(self.api.events, [])

    def test_scheduled_save_failure_is_persisted_and_blocks_power(self):
        self.api.fail_save = "89abcdef"
        self.scheduler.tick()
        record = self.scheduler.history["job:2026-12-26:05:00"]
        self.assertEqual(record["status"], "failed")
        self.assertEqual(json.loads(self.path.read_text())["history"]
                         ["job:2026-12-26:05:00"]["status"], "failed")
        self.assertEqual({event[0] for event in self.api.events}, {"save"})
        self.assertEqual(set(self.api.states.values()), {"running"})
        original = list(self.api.events)
        self.api.fail_save = None
        restarted = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)
        restarted.tick()
        self.assertEqual(self.api.events, original)

    def test_manual_operation_lock_prevents_scheduler_overlap(self):
        entered = threading.Event()
        release = threading.Event()
        finished = []
        def block_manual_save(_):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test failed to release manual operation")
        self.ctl.sleep = block_manual_save
        worker = threading.Thread(target=lambda: finished.append(self.ctl.run_target("stop", "island")))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.scheduler.tick()
            self.assertEqual(self.scheduler.history, {})
            self.assertEqual(self.api.events, [("save", "01234567", "saveworld")])
            self.now += 60
        finally:
            release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(finished, [True])
        self.assertEqual(self.api.events, [("save", "01234567", "saveworld"), ("stop", "01234567")])
        self.ctl.sleep = lambda _: None
        self.scheduler.tick()
        self.assertEqual(self.scheduler.history, {})
        self.assertEqual(self.api.states["89abcdef"], "running")

    def test_dst_repeated_minute_runs_only_first_fold(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo("Europe/Amsterdam")
        except ZoneInfoNotFoundError:
            self.skipTest("IANA database not installed on Windows")
        item = self.config["scheduler"]["schedules"][0]
        item.update(action="save", target="island", timezone="Europe/Amsterdam", time="02:30", days=[7])
        # 02:30 CEST, then 02:30 CET one hour later.
        first = dt.datetime(2026, 10, 25, 0, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(next_run(item, first - dt.timedelta(minutes=1)).timestamp(), first.timestamp())
        self.assertEqual(next_run(item, first).date(), dt.date(2026, 11, 1))
        self.now = first.timestamp()
        self.scheduler.tick()
        self.assertEqual(self.api.events, [("save", "01234567", "saveworld")])
        self.now += 3600
        self.scheduler.tick()
        restarted = Scheduler(self.ctl, self.path, module.atomic_write, wall=lambda: self.now)
        restarted.tick()
        self.assertEqual(self.api.events, [("save", "01234567", "saveworld")])
        self.assertEqual(list(restarted.history), ["job:2026-10-25:02:30"])

    def test_dst_second_fold_is_skipped_when_first_was_missed(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo("Europe/Amsterdam")
        except ZoneInfoNotFoundError:
            self.skipTest("IANA database not installed on Windows")
        self.config["scheduler"]["schedules"][0].update(
            action="save", target="island", timezone="Europe/Amsterdam", time="02:30", days=[7])
        self.now = dt.datetime(2026, 10, 25, 1, 30, tzinfo=dt.timezone.utc).timestamp()
        self.scheduler.tick()
        self.assertEqual(self.scheduler.history, {})
        self.assertEqual(self.api.events, [])

    def test_dst_nonexistent_hour_skipped(self):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo("Europe/Amsterdam")
        except ZoneInfoNotFoundError:
            self.skipTest("IANA database not installed on Windows")
        item = {"timezone":"Europe/Amsterdam","time":"02:30","days":[7]}
        before = dt.datetime(2026, 3, 29, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(next_run(item, before).date(), dt.date(2026, 4, 5))


if __name__ == "__main__":
    unittest.main()
