import contextlib
import copy
import io
import json
import os
import pathlib
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import paths
from ark_journal import AlreadyRunning, InstanceLock, Journal, KEEP_SECONDS
from ark_paths import locate, make_folders
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = "01234567", "89abcdef"


class JournalCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        make_folders(self.root)
        self.path = locate(self.root, "controller.sqlite3")
        self.said, self.now = [], 1000.0

    def journal(self):
        journal = Journal(self.path, wall=lambda: self.now, say=self.said.append)
        self.addCleanup(journal.close)
        return journal


class JournalTests(JournalCase):
    def test_survives_restart_and_reports_interruption_once(self):
        first = self.journal()
        first.remember(ISLAND, "offline")
        first.finish(first.begin("save", ["island"], "web"), "completed")
        operation = first.begin("restart", ["island", "ragnarok"], "console")
        first.signal(operation, "island", "stop", "sending")
        first.close()
        second = self.journal()
        self.assertEqual(second.desired(), {ISLAND: "offline"})
        item, = second.interrupted()
        self.assertEqual((item["action"], item["maps"], item["signals"]), ("restart", ["island", "ragnarok"], {"island": ["stop"]}))
        self.assertEqual(second.interrupted(), [])
        self.assertEqual([x["status"] for x in second.recent()], ["interrupted", "completed"])
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_retention_and_forgetting(self):
        journal = self.journal()
        old = journal.begin("save", ["island"], "web")
        journal.signal(old, "island", "stop", "accepted")
        journal.finish(old, "completed")
        self.now += KEEP_SECONDS + 1
        journal.finish(journal.begin("start", ["island"], "web"), "completed")
        self.assertEqual([x["action"] for x in journal.recent()], ["start"])
        self.assertEqual(journal.rows("SELECT * FROM signals"), [])
        journal.remember(ISLAND, "offline")
        journal.remember(RAGNAROK, "online")
        journal.forget_others({RAGNAROK})
        journal.close()
        self.assertEqual(self.journal().desired(), {RAGNAROK: "online"})

    def test_damaged_or_newer_file_is_kept_and_reported(self):
        self.path.write_bytes(b"not a database" * 100)
        journal = self.journal()
        self.assertTrue(journal.failed)
        self.assertIsNone(journal.begin("save", ["island"], "web"))  # manual work continues
        journal.remember(ISLAND, "online")
        self.assertEqual(len(self.said), 1)
        journal.close()
        self.assertEqual(self.path.read_bytes(), b"not a database" * 100)
        self.path.unlink()
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA user_version=99")
        self.assertTrue(self.journal().failed)
        self.assertIn("newer controller version", self.said[-1])

    @unittest.skipUnless(os.name == "posix", "POSIX")
    def test_second_instance_is_refused(self):
        lock = InstanceLock(locate(self.root, ".instance-lock"))
        with self.assertRaises(AlreadyRunning):
            InstanceLock(locate(self.root, ".instance-lock"))
        lock.close()
        InstanceLock(locate(self.root, ".instance-lock")).close()


class RestoreTests(JournalCase):
    """The state of maps after the controller process was replaced."""

    def controller(self, **config):
        self.api = getattr(self, "api", None) or FakeApi()
        self.events = []
        self.ctl = module.Controller({**copy.deepcopy(CONFIG), **config}, self.api, rcon=self.api, log=self.said.append,
                                     sleep=lambda _: None, clock=lambda: 0, journal=self.journal())
        self.ctl.event_sink = self.events.append
        return self.ctl

    def restore(self, *, resumed=False, autostart=True, blocked=False, **config):
        self.ctl.journal.close()
        self.controller(**config)
        self.api.events.clear()
        module.restore_maps(self.ctl, resumed=resumed, autostart=autostart, blocked=blocked)
        return [event[:2] for event in self.api.events]

    def intents(self):
        return {sid: value[0] for sid, value in self.ctl.intent_snapshot()[1].items()}

    def test_deliberately_stopped_map_stays_offline(self):
        self.controller().run_target("stop", "island")
        self.assertEqual(self.restore(), [])
        self.assertEqual(self.intents(), {ISLAND: "offline", RAGNAROK: "online"})
        self.assertIn("Not started: island", "\n".join(self.said))

    def test_controller_shutdown_does_not_change_wishes(self):
        self.controller().run_target("stop", "island")
        module.shutdown_maps(self.ctl, self.root / "guard")
        self.assertEqual(set(self.api.states.values()), {"offline"})
        self.assertEqual(self.restore(), [("start", RAGNAROK)])

    def test_unknown_maps_start_as_before(self):
        self.controller()
        self.api.states.update({ISLAND: "offline", RAGNAROK: "offline"})
        self.assertCountEqual(self.restore(), [("start", ISLAND), ("start", RAGNAROK)])

    def test_map_started_in_the_panel_is_adopted(self):
        self.controller().run_target("stop", "island")
        self.api.states[ISLAND] = "running"
        self.assertEqual(self.restore(), [])
        self.assertEqual(self.ctl.journal.desired()[ISLAND], "online")

    def test_without_autostart_outage_is_noticed_but_nothing_starts(self):
        self.controller().run_target("start", "all")
        self.api.states[ISLAND] = "offline"
        for options in ({"autostart": False}, {"blocked": True}, {"resumed": True}):
            with self.subTest(options):
                self.assertEqual(self.restore(**options), [])
                self.assertEqual(self.intents(), {ISLAND: "online", RAGNAROK: "online"})

    def test_after_normal_shutdown_without_autostart_there_is_no_false_alarm(self):
        self.controller().run_target("start", "all")
        module.shutdown_maps(self.ctl, self.root / "guard")
        self.assertEqual(self.restore(autostart=False), [])
        self.assertEqual(self.intents(), {})

    def test_unavailable_journal_blocks_automatic_work_only(self):
        self.controller().journal.close()
        self.path.write_bytes(b"damaged" * 200)
        self.api.states[ISLAND] = "offline"
        self.assertEqual(self.restore(), [])
        self.assertIn("AUTOSTART BLOCKED", "\n".join(self.said))
        self.assertFalse(self.ctl.run_target("save", "ragnarok", source="scheduler"))
        self.assertTrue(self.ctl.run_target("save", "ragnarok"))
        self.assertTrue(self.ctl.run_target("start", "island"))
        self.api.states[ISLAND] = "running"
        self.assertTrue(self.ctl.run_target("stop", "island"))

    def test_disk_error_during_an_operation_does_not_stop_it(self):
        self.controller()
        self.ctl.journal.db.close()
        self.assertTrue(self.ctl.run_target("stop", "island"))
        self.assertTrue(self.ctl.journal.failed)

    def interrupt(self, action, target, at):
        """Kill the operation at a call, as if the process disappeared: no cleanup runs."""
        class Killed(BaseException):
            pass
        ctl, journal = self.controller(), self.ctl.journal
        original = self.api.power
        def power(sid, sent):
            if at == "before":
                raise Killed
            original(sid, sent)
            if at == "after":
                raise Killed
        with patch.object(self.api, "power", power), patch.object(journal, "finish"), self.assertRaises(Killed):
            ctl.run_target(action, target)

    def test_interrupted_restart_is_reported_not_repeated(self):
        for at, state in (("before", "running"), ("after", "offline")):
            with self.subTest(at):
                self.api = FakeApi()
                self.interrupt("restart", "island", at)
                self.api.states[ISLAND] = state
                self.said.clear()
                self.assertEqual(self.restore(autostart=False), [])
                text = "\n".join(self.said)
                self.assertIn("INTERRUPTED: restart of island (console", text)
                self.assertIn(f"island: stop signal sent; now {state}", text)
                self.assertEqual([e["kind"] for e in self.events], ["operation_interrupted"])
                self.assertEqual(self.intents()[ISLAND], "online")  # an offline map becomes a health alert
                self.said.clear()
                self.restore(autostart=False)
                self.assertNotIn("INTERRUPTED", "\n".join(self.said))

    def test_interrupted_stop_follows_the_panel(self):
        self.interrupt("stop", "island", "after")
        self.api.states[ISLAND] = "offline"
        self.assertEqual(self.restore(), [])
        self.assertEqual(self.intents(), {ISLAND: "offline", RAGNAROK: "online"})

    def test_failed_operation_and_history(self):
        self.controller()
        with patch.object(self.api, "save_world", side_effect=RuntimeError("no")):
            self.assertFalse(self.ctl.run_target("stop", "island"))
        self.ctl.run_target("save", "ragnarok", source="web")
        self.said.clear()
        module.show_history(self.ctl)
        self.assertRegex(self.said[0], r"save ragnarok \| web \| completed$")
        self.assertRegex(self.said[1], r"stop island \| console \| failed$")

    def test_removed_map_is_forgotten(self):
        self.controller().run_target("stop", "island")
        path = locate(self.root, "controller.json")
        raw = json.dumps(self.ctl.config).encode()
        path.write_bytes(raw)
        store = module.ConfigStore(path, self.ctl, raw)
        with contextlib.redirect_stdout(io.StringIO()):
            store.command(["map", "disable", "island"])
        self.assertNotIn(ISLAND, self.ctl.journal.desired())


@unittest.skipUnless(os.name == "posix", "POSIX")
class KillTests(JournalCase):
    def test_sigkill_during_a_save_leaves_a_readable_journal(self):
        code = f"""
import sys, time
sys.path[:0] = [{str(paths.APP)!r}, {str(paths.EGG / 'tests')!r}]
from test_controller import CONFIG, FakeApi, module
from ark_journal import Journal
api = FakeApi()
ctl = module.Controller(CONFIG, api, rcon=api, journal=Journal({str(self.path)!r}))
api.save_world = lambda *a, **k: (print("SAVING", flush=True), time.sleep(60))
ctl.run_target("stop", "island")
"""
        process = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 20
            while "SAVING" not in process.stdout.readline():
                self.assertLess(time.monotonic(), deadline)
            process.send_signal(signal.SIGKILL)
        finally:
            process.kill()
            process.wait(10)
            process.stdout.close()
        item, = self.journal().interrupted()
        self.assertEqual((item["action"], item["signals"]), ("stop", {}))
        self.assertEqual(self.journal().desired(), {})


if __name__ == "__main__":
    unittest.main()
