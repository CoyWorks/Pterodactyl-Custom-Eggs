import copy
import datetime as dt
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import paths
from test_controller import CONFIG, FakeApi, module
from ark_integrations import TransientMetadataError
from ark_save_verification import panel_stamp, timestamp_ns, verification_settings, is_fresh


def listing(stamp, filename="TheIsland.ark", size=1024, **extra):
    return {"data": [{"attributes": {"name": filename, "modified_at": stamp,
                                     "size": size, "is_file": True, "is_symlink": False, **extra}}]}


OLD = "2026-12-26T14:00:00+00:00"
NEW = "2026-12-26T14:00:01+00:00"
NEWER = "2026-12-26T14:00:02+00:00"


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(CONFIG)
        self.config["servers"]["island"]["save_verification"] = {
            "enabled": True, "method": "pterodactyl",
            "file": "ShooterGame/Saved/SavedArks/TheIsland.ark",
            "timeout_seconds": 10, "poll_interval_seconds": 1, "stable_seconds": 2}
        self.api = FakeApi()
        self.now = 0
        self.logs = []
        self.events = []
        self.metadata = [listing(OLD), listing(NEW)]
        self.calls = []
        def read(sid, directory, *, timeout):
            self.calls.append((sid, directory, timeout))
            value = self.metadata.pop(0) if len(self.metadata) > 1 else self.metadata[0]
            if isinstance(value, Exception):
                raise value
            return value
        self.api.list_files = read
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, log=self.logs.append,
                                     sleep=lambda n: setattr(self, "now", self.now + n),
                                     clock=lambda: self.now, wall=lambda: 0)
        self.ctl.event_sink = self.events.append

    def test_file_update_and_stability(self):
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.assertEqual(self.now, 2)
        self.assertEqual([x["kind"] for x in self.events][:3],
                         ["save_rcon_confirmed", "save_file_updated", "save_verified"])
        self.assertIn("last_verified=", self.ctl.save_verifier.summary("island"))
        self.assertEqual(self.calls[0][:2], ("01234567", "ShooterGame/Saved/SavedArks"))
        self.assertTrue(any("SAVE VERIFIED" in line for line in self.logs))

    def test_change_during_stability_resets_window(self):
        self.metadata = [listing(OLD), listing(NEW), listing(NEWER), listing(NEWER, size=2048)]
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.assertEqual(self.now, 4)
        self.assertEqual(sum(x["kind"] == "save_file_updated" for x in self.events), 3)

    def test_unchanged_file_blocks_forced_stop_all(self):
        self.metadata = [listing(OLD)]
        self.assertFalse(self.ctl.run_target("stop", "all", force_players=True))
        self.assertEqual(self.now, 10)
        self.assertNotIn("stop", [x[0] for x in self.api.events])
        self.assertTrue(any(x["kind"] == "save_verification_timeout" for x in self.events))

    def test_rcon_failure_cannot_be_rescued_by_file_change(self):
        self.api.fail_save = "01234567"
        self.assertFalse(self.ctl.run_target("restart", "island"))
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("start", [x[0] for x in self.api.events])
        self.assertNotIn("stop", [x[0] for x in self.api.events])
        self.assertTrue(any(x["kind"] == "save_verification_failed" for x in self.events))

    def test_bad_baseline_no_rcon(self):
        self.metadata = [listing(OLD, filename="TheIsland_old.ark")]
        self.assertFalse(self.ctl.run_target("save", "island"))
        self.assertEqual(self.api.events, [])

    def test_missing_after_rcon_blocks(self):
        self.metadata = [listing(OLD), {"data": []}]
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertEqual([x[0] for x in self.api.events], ["save"])

    def test_panel_transient_error_restarts_stability_window(self):
        self.metadata = [listing(OLD), listing(NEW), TransientMetadataError("502"),
                         {"data": []}, listing(NEW)]
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.assertEqual(self.now, 5)
        self.assertTrue(any("SAVE VERIFIED" in line for line in self.logs))

    def test_panel_integrity_failure_is_immediate(self):
        self.metadata = [listing(OLD), listing(NEW, is_symlink=True)]
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertEqual(self.now, 0)

    def test_bridge_transient_and_integrity_errors(self):
        self.config["backup"] = {"enabled": True}
        self.config["servers"]["island"]["save_verification"]["method"] = "bridge"
        def row(mtime, sid="01234567"):
            return {"server_id": sid, "world_file": "TheIsland.ark",
                    "stamp": {"mtime_ns": mtime, "size": 20, "inode": 1, "ctime_ns": mtime}}
        values = [row(10), row(20), TransientMetadataError("missing"), row(20)]
        def sample(*a, **k):
            value = values.pop(0) if len(values) > 1 else values[0]
            if isinstance(value, Exception):
                raise value
            return value
        self.ctl.backup.world_stat = sample
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.assertEqual(self.now, 4)
        values[:] = [row(20), row(30, "89abcdef")]
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertEqual(self.now, 4)
        values[:] = [row(20), TransientMetadataError("missing")]
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertEqual(self.now, 14)
        self.assertNotIn("stop", [e[0] for e in self.api.events])

    def test_same_timestamp_size_change_not_fresh(self):
        self.metadata = [listing(OLD), listing(OLD, size=2048)]
        self.assertFalse(self.ctl.run_target("save", "island"))

    def test_clock_skew_and_regressing_source_timestamp(self):
        # The controller wall clock is 1970, unlike the remote file clock.
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.metadata = [listing(OLD), listing(NEWER), listing(NEW)]
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertIn("file-verification=failed", self.ctl.save_verifier.summary("island"))
        self.assertNotIn("stop", [x[0] for x in self.api.events])

    def test_backup_uses_observed_file_timestamp(self):
        self.config["backup"] = {"enabled": True, "policy": "required"}
        self.metadata = [listing(OLD), listing(NEW), listing(NEW), listing(NEW), listing(NEW), listing(NEWER)]
        with patch.object(self.ctl.backup, "snapshot", return_value=True) as snapshot:
            self.assertTrue(self.ctl.run_target("stop", "island"))
        self.assertEqual(snapshot.call_args.kwargs["fresh_after"]["island"], timestamp_ns(NEW) / 10**9)

    def test_bridge_identity_and_inode_replacement(self):
        self.config["backup"] = {"enabled": True}
        self.config["servers"]["island"]["save_verification"]["method"] = "bridge"
        stamps = [{"mtime_ns": 10, "size": 20, "inode": 1, "ctime_ns": 20},
                  {"mtime_ns": 10, "size": 20, "inode": 2, "ctime_ns": 21}]
        def world_stat(name, *, timeout):
            return {"server_id": "01234567", "world_file": "TheIsland.ark",
                    "stamp": stamps.pop(0) if len(stamps) > 1 else stamps[0]}
        self.ctl.backup.world_stat = world_stat
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.ctl.backup.world_stat = lambda *a, **k: {"server_id": "89abcdef", "world_file": "TheIsland.ark", "stamp": stamps[0]}
        self.assertFalse(self.ctl.run_target("stop", "island"))
        self.assertNotIn("stop", [e[0] for e in self.api.events])

    def test_config_change_invalidates_display(self):
        self.assertTrue(self.ctl.run_target("save", "island"))
        self.config["servers"]["island"]["save_verification"]["file"] = "ShooterGame/Saved/SavedArks/Other.ark"
        self.assertIn("no current attempt", self.ctl.save_verifier.summary("island"))

    def test_legacy_config_no_file_requests(self):
        self.assertTrue(self.ctl.run_target("save", "ragnarok"))
        self.assertEqual(self.calls, [])
        self.assertIn("disabled", self.ctl.save_verifier.summary("ragnarok"))


class MetadataTests(unittest.TestCase):
    def test_reject_invalid_and_symlink(self):
        for data in (listing(OLD, is_symlink=True), listing(OLD, size=0),
                     listing("2026-12-26T14:00:00"), listing(OLD, size=True),
                     {"data": []}, {"data": listing(OLD)["data"] * 2}):
            with self.assertRaises((ValueError, TypeError, TransientMetadataError)):
                panel_stamp(data, "TheIsland.ark")

    def test_validate_paths_and_config(self):
        for path in ("/TheIsland.ark", "../TheIsland.ark", "foo/../TheIsland.ark", "foo\\TheIsland.ark", "TheIsland.ark.bak"):
            with self.assertRaises(ValueError):
                verification_settings({"save_verification": {"enabled": True, "file": path}})
        config = copy.deepcopy(CONFIG)
        config["servers"]["island"]["save_verification"] = {"enabled": True, "method": "bridge", "file": "ShooterGame/Saved/SavedArks/TheIsland.ark"}
        with self.assertRaises(ValueError):
            module.validate_config(config)

    def test_api_query_encodes_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            api = module.ApiClient("https://panel.example.invalid", pathlib.Path(temp) / "key")
            with patch.object(api, "request", return_value=listing(OLD)) as req:
                api.list_files("01234567", "ShooterGame/Saved/Custom Saves", timeout=3)
                args = req.call_args
                self.assertEqual(args.args[0], "01234567")
                self.assertEqual(args.args[1], "files/list?directory=%2FShooterGame%2FSaved%2FCustom+Saves")
                self.assertEqual(args.kwargs["timeout"], 3)
                self.assertGreater(args.kwargs["max_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
