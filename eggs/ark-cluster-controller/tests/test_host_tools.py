import copy
import datetime as dt
import gzip
import io
import json
import os
import pathlib
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HOST = pathlib.Path(__file__).resolve().parents[1] / "backup" / "host_tools"
sys.path.insert(0, str(HOST))
from ark_archive import archives, inventory, marker, publish, prune, verify, file_digest
from ark_restore import OfflineGuard, restore_world, select_archive, stage_coordinated
from ark_watch import Watcher
from host_config import validate_config

UUID1 = "01234567-aaaa-bbbb-cccc-0123456789ab"
UUID2 = "89abcdef-aaaa-bbbb-cccc-0123456789ab"


class HostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        # Windows AppContainer can forbid hard links even within a writable
        # directory. Simulate only that primitive in local tests; Linux CI
        # exercises the real atomic link and ownership behavior.
        if os.name == "nt":
            probe = self.root / "link-probe"
            dest = self.root / "link-dest"
            probe.write_bytes(b"test")
            try:
                os.link(probe, dest)
            except PermissionError:
                def exclusive_copy(src, target, **kwargs):
                    with open(src, "rb") as reader, open(target, "xb") as writer:
                        shutil.copyfileobj(reader, writer)
                mock = patch("os.link", side_effect=exclusive_copy)
                mock.start()
                self.addCleanup(mock.stop)
            finally:
                probe.unlink(missing_ok=True)
                dest.unlink(missing_ok=True)
        self.save = self.root / "save"
        self.other = self.root / "other"
        self.backup = self.root / "backup"
        self.cluster = self.root / "cluster"
        self.bridge = self.root / "bridge"
        for path in (self.save, self.other, self.backup, self.cluster, self.bridge):
            path.mkdir()
        (self.save / "TheIsland.ark").write_bytes(b"world-one")
        (self.save / "one.arkprofile").write_bytes(b"profile")
        (self.save / "TheIsland_old.ark").write_bytes(b"old")
        (self.other / "Ragnarok.ark").write_bytes(b"world-two")
        self.config = validate_config({"maps": {
            "island": {"uuid": UUID1, "save_dir": str(self.save), "backup_dir": str(self.backup), "world_file": "TheIsland.ark"},
            "ragnarok": {"uuid": UUID2, "save_dir": str(self.other), "backup_dir": str(self.root / "other-backup"), "world_file": "Ragnarok.ark"}},
            "cluster": {"source_dir": str(self.cluster), "backup_dir": str(self.root / "cluster-backup")},
            "bridge_backup_dir": str(self.bridge), "retain": 1, "quiet_seconds": 2, "world_age_seconds": 1})
        self.clock = 0
        self.wall = max((self.save / "TheIsland.ark").stat().st_mtime, (self.save / "TheIsland.ark").stat().st_ctime) + 10

    def snapshot(self):
        files = inventory(self.save, "TheIsland.ark")
        return publish(self.save, self.backup, files, "TheIsland.ark", marker(files, "TheIsland.ark"), now=self.wall)

    def test_map_watcher_dedup_and_legacy_format(self):
        watch = Watcher(self.config, "island", clock=lambda: self.clock, wall=lambda: self.wall)
        self.assertIsNone(watch.check())
        self.clock += 2
        path = watch.check()
        self.assertEqual(verify(path, "TheIsland.ark"), "sha256")
        with tarfile.open(path) as tar:
            self.assertEqual(set(tar.getnames()), {"TheIsland.ark", "one.arkprofile"})
        restarted = Watcher(self.config, "island", clock=lambda: self.clock, wall=lambda: self.wall)
        restarted.initialize()
        self.assertIsNone(restarted.check())
        self.clock += 3
        self.assertIsNone(restarted.check())
        self.assertEqual(archives(self.backup, "TheIsland.ark"), [path])

    def test_changed_profile_resets_stability(self):
        watch = Watcher(self.config, "island", clock=lambda: self.clock, wall=lambda: self.wall)
        watch.check()
        self.clock += 2
        (self.save / "one.arkprofile").write_bytes(b"new")
        self.assertIsNone(watch.check())
        self.clock += 2
        self.assertIsNotNone(watch.check())

    def test_cluster_return_to_empty_is_new_snapshot(self):
        watch = Watcher(self.config, "cluster", clock=lambda: self.clock, wall=lambda: self.wall)
        def capture():
            watch.check()
            self.clock += 2
            self.wall += 2
            return watch.check()
        first = capture()
        (self.cluster / "transfer").write_bytes(b"transfer")
        second = capture()
        (self.cluster / "transfer").unlink()
        third = capture()
        self.assertNotEqual(first, third)
        self.assertTrue(third.exists())
        self.assertFalse(second.exists())
        self.assertEqual(verify(third), "sha256")

    def test_invalid_archive_cannot_evict_valid(self):
        valid = self.snapshot()
        bad = self.backup / "ark-save-20990101T000000.000000000Z-aaaaaaaaaaaaaaaaaaaaaaaa.tar.gz"
        bad.write_bytes(b"corrupt")
        prune(self.backup, "TheIsland.ark", 1)
        self.assertTrue(valid.exists())
        self.assertTrue(bad.exists())

    def test_partial_archive_failure_preserves_existing(self):
        original = self.snapshot()
        (self.save / "TheIsland.ark").write_bytes(b"new")
        with patch("ark_archive.verify", side_effect=ValueError("test")):
            with self.assertRaises(ValueError):
                self.snapshot()
        self.assertEqual(archives(self.backup, "TheIsland.ark"), [original])
        self.assertEqual(list(self.backup.glob("*.partial")), [])

    def test_restore_safety_original_and_profile_untouched(self):
        arc = self.snapshot()
        live = self.save / "TheIsland.ark"
        live.write_bytes(b"new world")
        (self.save / "one.arkprofile").write_bytes(b"new profile")
        checks = []
        safety = restore_world(self.config["maps"]["island"], arc, lambda: checks.append(True), confirm=True)
        self.assertEqual(safety.read_bytes(), b"new world")
        self.assertEqual(live.read_bytes(), b"world-one")
        self.assertEqual((self.save / "one.arkprofile").read_bytes(), b"new profile")
        self.assertEqual(len(checks), 2)

    def test_restore_refuses_second_offline_check(self):
        arc = self.snapshot()
        live = self.save / "TheIsland.ark"
        live.write_bytes(b"new world")
        checks = iter([True, False])
        def guard():
            if not next(checks):
                raise RuntimeError("peer active")
        with self.assertRaises(RuntimeError):
            restore_world(self.config["maps"]["island"], arc, guard, confirm=True)
        self.assertEqual(live.read_bytes(), b"new world")
        self.assertEqual(list(self.save.glob("*.bak")), [])

    @unittest.skipUnless(os.name == "posix", "POSIX symlinks")
    def test_restore_refuses_swapped_staging_file(self):
        arc = self.snapshot()
        live = self.save / "TheIsland.ark"
        live.write_bytes(b"new world")
        victim = self.save.parent / "victim"
        victim.write_bytes(b"untouched")
        victim.chmod(0o600)
        calls = []
        def guard():
            calls.append(1)
            if len(calls) == 2:
                staged = next(self.save.glob("*.partial"))
                staged.unlink()
                staged.symlink_to(victim)
        with self.assertRaisesRegex(ValueError, "Staged world was replaced"):
            restore_world(self.config["maps"]["island"], arc, guard, confirm=True)
        self.assertEqual(live.read_bytes(), b"new world")
        self.assertFalse(live.is_symlink())
        self.assertEqual(victim.read_bytes(), b"untouched")
        self.assertEqual(victim.stat().st_mode & 0o777, 0o600)

    def test_restore_refuses_sidecar(self):
        arc = self.snapshot()
        (self.save / "TheIsland.ark-wal").write_bytes(b"wal")
        with self.assertRaises(ValueError):
            restore_world(self.config["maps"]["island"], arc, lambda: None, confirm=True)

    def test_restore_select_time_and_traversal(self):
        arc = self.snapshot()
        self.assertEqual(select_archive(self.backup, "TheIsland.ark", archive=arc.name), arc)
        self.assertEqual(select_archive(self.backup, "TheIsland.ark", minutes=0, now=dt.datetime.fromtimestamp(self.wall, dt.timezone.utc)), arc)
        with self.assertRaises(ValueError):
            select_archive(self.backup, "TheIsland.ark", archive="../" + arc.name)

    def test_legacy_crc_compatible(self):
        arc = self.snapshot()
        arc.with_name(arc.name + ".json").unlink()
        self.assertEqual(verify(arc, "TheIsland.ark"), "legacy-crc")

    def bundle(self, extra=None):
        arc = self.bridge / "restore-20261226T120000-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.tar.gz"
        files = {"maps/island/TheIsland.ark": b"one", "maps/ragnarok/Ragnarok.ark": b"two", "cluster/upload": b"transfer"}
        if extra:
            files.update(extra)
        with tarfile.open(arc, "w:gz") as tar:
            for name, blob in files.items():
                member = tarfile.TarInfo(name)
                member.size = len(blob)
                tar.addfile(member, io.BytesIO(blob))
        arc.with_name(arc.name + ".json").write_text(json.dumps({"archive":arc.name,"mode":"coordinated","maps":["island","ragnarok"],
            "include_cluster":True,"verified":True,"sha256":file_digest(arc),"file_count":len(files)}))
        return arc

    def test_coordinate_stage_only(self):
        arc = self.bundle()
        out = stage_coordinated(self.config, arc, self.root / "staging")
        self.assertEqual((out / "maps/island/TheIsland.ark").read_bytes(), b"one")
        self.assertEqual((out / "cluster/upload").read_bytes(), b"transfer")
        self.assertTrue((out / ".verified-bundle.json").exists())
        self.assertEqual((self.save / "TheIsland.ark").read_bytes(), b"world-one")

    def test_bundle_rejects_traversal_and_live_destination(self):
        arc = self.bundle({"cluster/../../evil": b"bad"})
        with self.assertRaises(ValueError):
            stage_coordinated(self.config, arc, self.root / "staging")
        self.assertFalse((self.root / "staging").exists())
        arc = self.bundle()
        with self.assertRaises(ValueError):
            stage_coordinated(self.config, arc, self.save / "staging")

    def test_bundle_rejects_independent_and_corrupt(self):
        arc = self.bundle()
        side = arc.with_name(arc.name + ".json")
        meta = json.loads(side.read_text())
        meta["mode"] = "independent"
        side.write_text(json.dumps(meta))
        with self.assertRaises(ValueError):
            stage_coordinated(self.config, arc, self.root / "staging")
        arc = self.bundle()
        arc.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            stage_coordinated(self.config, arc, self.root / "staging")

    def test_overlapping_paths_rejected(self):
        config = copy.deepcopy(self.config)
        config["maps"]["island"]["backup_dir"] = str(self.save / "backup")
        with self.assertRaises(ValueError):
            validate_config(config)

    def test_restore_guard_sends_explicit_user_agent(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return b'{"attributes":{"current_state":"offline"}}'
        class Opener:
            def open(self, request, timeout):
                self.agent = request.get_header("User-agent")
                return Response()
        guard = object.__new__(OfflineGuard)
        guard.base = "https://panel.example.invalid"
        guard.token = "test-key"
        guard.opener = Opener()
        self.assertEqual(guard.request(UUID1, "/resources")["current_state"], "offline")
        self.assertEqual(guard.opener.agent, "CoyWorks-ARK-Host-Restore/1.0")

    def test_guard_checks_all_peers(self):
        key = self.root / "panel.key"
        key.write_text("test-key")
        key.chmod(0o600)
        # Production key permissions require root; inject trusted config rather
        # than weaken the real permission check for a developer test.
        guard = object.__new__(OfflineGuard)
        guard.maps = self.config["maps"]
        guard.run = lambda *a, **k: type("Result", (), {"stdout": UUID1 + "\texited\n" + UUID2 + "\trunning\n"})()
        guard.request = lambda uid, suffix="": {"uuid": uid, "current_state": "offline"}
        with self.assertRaises(RuntimeError):
            guard.check()
        guard.run = lambda *a, **k: type("Result", (), {"stdout": UUID1 + "\texited\n" + UUID2 + "\texited\n"})()
        guard.request = lambda uid, suffix="": {"uuid": uid, "current_state": "running" if uid == UUID2 else "offline"}
        with self.assertRaises(RuntimeError):
            guard.check()
        guard.request = lambda uid, suffix="": {"uuid": uid, "current_state": "offline"}
        guard.check()


if __name__ == "__main__":
    unittest.main()
