import contextlib
import copy
import datetime as dt
import io
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest.mock import patch

import paths
from ark_maintenance import Scheduler
from ark_paths import locate, make_folders
from test_controller import CONFIG, FakeApi, module


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        make_folders(self.root)
        self.marker = locate(self.root, ".update-prepared")
        self.now = 0
        self.api, self.logs, self.events = FakeApi(), [], []
        self.ctl = module.Controller(copy.deepcopy(CONFIG), self.api, rcon=self.api, log=self.logs.append,
                                     sleep=lambda _: None, clock=lambda: self.now)
        self.ctl.event_sink = self.events.append

    def kinds(self):
        return [event["kind"] for event in self.events]

    def test_prepared_update_blocks_every_action_until_cancelled(self):
        self.assertTrue(self.ctl.prepare_update())
        for action in ("start", "stop", "restart", "save", "backup"):
            self.assertFalse(self.ctl.run_target(action, "all"))
        self.assertTrue(self.ctl.run_target("status", "all"))
        self.assertEqual(self.api.events, [])
        self.assertTrue(self.ctl.cancel_update())
        self.assertFalse(self.ctl.cancel_update())
        self.assertTrue(self.ctl.run_target("save", "all"))

    def test_expiry_is_exact_and_announced_once(self):
        scheduler = Scheduler(self.ctl, self.root / "journal.json", module.atomic_write)
        self.ctl.prepare_update()
        self.now = module.UPDATE_WINDOW_SECONDS - 1
        scheduler.tick()
        self.assertTrue(self.ctl.update_pending())
        self.now += 1
        self.assertFalse(self.ctl.update_pending())
        scheduler.tick()
        scheduler.tick()
        self.assertEqual(self.kinds(), ["update_prepared", "update_expired"])
        self.assertTrue(self.ctl.run_target("save", "all"))

    def test_refused_during_maintenance_and_unneeded_when_read_only(self):
        with self.assertRaises(ValueError):
            self.ctl.prepare_update(scheduled=lambda: True)
        self.ctl.manual_maintenance_pending = True
        with self.assertRaises(ValueError):
            self.ctl.prepare_update()
        self.ctl.manual_maintenance_pending = False
        self.ctl.enabled = False
        self.assertFalse(self.ctl.prepare_update())
        self.assertFalse(self.ctl.update_pending())

    def test_due_schedule_and_manual_countdown_are_refused(self):
        self.ctl.config["scheduler"] = {"enabled": True, "schedules": [
            {"name": "save", "action": "save", "target": "all", "time": "05:00", "timezone": "UTC", "days": [1]}]}
        self.ctl.config["players"] = {"enabled": True}
        due = dt.datetime(2026, 12, 28, 5, 0, 1, tzinfo=dt.timezone.utc).timestamp()
        scheduler = Scheduler(self.ctl, self.root / "journal.json", module.atomic_write, wall=lambda: due)
        self.ctl.prepare_update()
        with self.assertRaises(ValueError):
            scheduler.queue_manual("stop", "all", 60)
        scheduler.tick()
        self.assertEqual([v["status"] for v in scheduler.history.values()], ["skipped"])
        self.ctl.cancel_update()
        scheduler.tick()
        self.assertEqual(self.api.events, [])  # never replayed

    def test_resume_adopts_running_maps_only_once(self):
        self.api.states["89abcdef"] = "offline"
        self.marker.touch()
        self.assertTrue(module.update_marker_valid(self.marker))
        module.restore_maps(self.ctl, resumed=True, autostart=True, blocked=False)
        self.assertEqual(self.api.events, [])
        self.assertEqual({k: v[0] for k, v in self.ctl.intent_snapshot()[1].items()}, {"01234567": "online"})
        self.assertFalse(module.update_marker_valid(self.marker))

    def test_waiting_settings_guard_the_first_automatic_start(self):
        """The whole start of the controller: an interrupted write to a settings file must keep the map down."""
        config = copy.deepcopy(CONFIG)
        config["autostart"] = True
        config["servers"]["island"]["game_settings"] = "write"
        locate(self.root, "controller.json").write_text(json.dumps(config))
        locate(self.root, "api.key").write_text("key")
        self.api.states = dict.fromkeys(self.api.states, "offline")
        journal = module.Journal(locate(self.root, "controller.sqlite3"), say=self.logs.append)
        self.addCleanup(journal.close)
        number = journal.add_change("01234567", "XPMultiplier", "2")
        self.assertTrue(journal.start_changes([number], "before", "after"))

        class Enough(Exception):
            pass
        real = module.restore_maps

        def first_start(*args, **options):
            real(*args, **options)
            raise Enough
        with (patch.object(module, "ROOT", self.root), patch.object(module, "ApiClient", lambda *_: self.api), patch.object(module, "restore_maps", first_start),
              patch.object(module, "START_RETRY_SECONDS", 0), patch.object(module, "console_line", self.logs.append), self.assertRaises(Enough)):
            module.serve(journal)
        self.assertEqual(self.api.events, [("start", "89abcdef")])
        self.assertIn("NOT STARTED", "\n".join(self.logs))

    def test_stale_marker_uses_normal_autostart(self):
        self.marker.touch()
        old = self.marker.stat().st_mtime - module.UPDATE_MARKER_SECONDS - 60
        os.utime(self.marker, (old, old))
        self.assertFalse(module.update_marker_valid(self.marker))
        self.assertFalse(self.marker.exists())

    def run_main(self, *commands, **config):
        locate(self.root, "controller.json").write_text(json.dumps({**CONFIG, **config}))
        original = module.Controller
        def controller(config, api, **options):
            self.started = original(config, api, rcon=self.api, sleep=lambda _: None, **options)
            return self.started
        output = io.StringIO()
        with (patch.object(module, "ROOT", self.root), patch.object(module, "ApiClient", lambda *_: self.api),
              patch.object(module, "Controller", controller), patch("sys.stdin", io.StringIO("\n".join(commands) + "\n")),
              contextlib.redirect_stdout(output)):
            module.main()
        return output.getvalue()

    def test_full_update_cycle_leaves_maps_untouched(self):
        self.api.states["89abcdef"] = "offline"  # deliberately offline map
        self.marker.touch()  # keep autostart out of the first run
        before = dict(self.api.states)
        output = self.run_main("update prepare", "shutdown")
        self.assertIn("UPDATE PREPARED", output)
        self.assertIn("No game servers stopped", output)
        self.assertTrue(self.marker.exists())
        self.assertFalse(locate(self.root, ".shutdown-incomplete").exists())
        output = self.run_main("update prepare", "update cancel", "status all")
        self.assertIn("no maps started. Running maps: island", output)
        self.assertEqual(self.api.events, [])
        self.assertEqual(self.api.states, before)
        self.assertFalse(self.marker.exists())

    def test_running_maps_stay_monitored_with_autostart_off(self):
        self.api.states["89abcdef"] = "offline"
        self.run_main("update prepare", "shutdown", autostart=False)
        output = self.run_main("status all", autostart=False)
        self.assertIn("Running maps: island.", output)
        self.assertEqual({k: v[0] for k, v in self.started.intent_snapshot()[1].items()}, {"01234567": "online"})
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.api.events, [])
        output = self.run_main("status all", autostart=False)  # an ordinary start adopts and starts nothing
        self.assertNotIn("Resumed", output)
        self.assertEqual(self.api.events, [])

    def test_recovery_command_is_connected(self):
        self.assertIn("Crash detection needs health monitoring", self.run_main("recovery"))

    def test_mods_are_connected(self):
        self.assertNotIn("AttributeError", self.run_main("mods"))

    def test_player_list_is_connected(self):
        self.assertIn("The player list is empty", self.run_main("whitelist"))

    def test_profiles_are_connected(self):
        self.assertIn("No profiles yet", self.run_main("profiles"))

    def test_settings_commands_are_connected(self):
        output = self.run_main("settings changes", "settings cancel 5", "settings nowhere")
        for part in ("No changes yet.", "This change is not waiting any more", "Use settings, settings MAP, settings set"):
            self.assertIn(part, output)
        self.assertNotIn("AttributeError", output)

    def test_location_conflict_stops_before_anything_happens(self):
        shutil.rmtree(self.root / "secrets")
        (self.root / "secrets").write_text("not a folder")
        with self.assertRaises(SystemExit) as caught:
            self.run_main("version")
        self.assertIn("FILE LOCATION ERROR", str(caught.exception))
        self.assertEqual(self.api.events, [])

    def test_console_broadcast_and_version(self):
        sent = []
        self.api.announce = lambda name, spec, message, *, timeout: sent.append((name, message))
        output = self.run_main("version", "broadcast island Let's meet at \"base\" & co", "broadcast all", "BROADCAST nowhere hi")
        self.assertEqual(sent, [("island", "Let's meet at \"base\" & co")])
        self.assertEqual(output.count(f"Controller version {module.VERSION}; mode: LIVE"), 2)
        self.assertIn("ERROR: Use broadcast", output)
        self.assertIn("ERROR: Unknown map or group", output)
        self.assertEqual(self.api.events, [])

    def test_cancelled_update_restores_normal_shutdown(self):
        self.run_main("update prepare", "update cancel", "shutdown")
        self.assertEqual([event[0] for event in self.api.events], ["save", "save", "stop", "stop"])
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
