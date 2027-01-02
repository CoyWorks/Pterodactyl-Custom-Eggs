import copy
import io
import tarfile
import importlib.util
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

import paths
from test_controller import CONFIG, FakeApi, module
from ark_integrations import BackupClient, DiscordNotifier, envelope, verify_envelope, spool_write, TransientMetadataError

PATH = pathlib.Path(__file__).resolve().parents[1] / "backup" / "backup_bridge.py"
spec = importlib.util.spec_from_file_location("backup_bridge", PATH)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.spool = self.root / "spool"
        for name in ("requests", "responses"):
            (self.spool / name).mkdir(parents=True)
        self.source = self.root / "saves"
        self.source.mkdir()
        (self.source / "TheIsland.ark").write_bytes(b"world")
        (self.source / "one.arkprofile").write_bytes(b"profile")
        (self.source / "old-world.ark").write_bytes(b"old")
        cluster = self.root / "cluster"
        cluster.mkdir()
        (cluster / "transfer").write_bytes(b"transfer")
        (self.root / "backup.key").write_bytes(b"test-secret")
        self.backup = bridge.Bridge({"spool_path": str(self.spool), "backup_path": str(self.root / "archives"),
                                     "secret_file": str(self.root / "backup.key"), "maps": {"island": {
                                        "id":"01234567","save_dir":str(self.source),"world_file":"TheIsland.ark"}},
                                     "cluster_dir":str(cluster),"quiet_seconds":1,"retain":1},
                                    sleep=lambda _: None, offline_check=lambda: True)
        self.payload = {"id":"a"*32,"issued":time.time(),"action":"backup","maps":["island"],
                        "mode":"independent","fresh_after":{},"include_cluster":True}

    def test_verified_archive_and_retention(self):
        first = self.backup.snapshot(self.payload)
        self.assertTrue(first["verified"])
        self.assertEqual(first["file_count"], 3)
        second = self.backup.snapshot(self.payload)
        self.assertNotEqual(first["archive"], second["archive"])
        self.assertTrue((self.backup.output / second["archive"]).exists())
        self.assertFalse((self.backup.output / first["archive"]).exists())
        self.assertTrue(self.backup.metadata()[0]["verified"])
        (self.backup.output / second["archive"]).write_bytes(b"corrupt")
        self.assertFalse(self.backup.metadata()[0]["verified"])

    def test_cache_unchanged_and_explicit_recheck(self):
        point = self.backup.snapshot(self.payload)
        path = self.backup.output / point["archive"]
        with patch.object(bridge, "file_digest", wraps=bridge.file_digest) as digest:
            self.assertTrue(self.backup.status()["restore_points"][0]["verified"])
            self.assertTrue(self.backup.status()["restore_points"][0]["verified"])
            digest.assert_not_called()
            self.assertTrue(self.backup.status(force=True)["restore_points"][0]["verified"])
            digest.assert_called_once_with(path)
        # Replacing a sidecar invalidates a cached result even when the archive is unchanged.
        sidecar = path.with_name(path.name + ".json")
        meta = json.loads(sidecar.read_text())
        meta["sha256"] = "0" * 64
        sidecar.write_text(json.dumps(meta))
        self.assertFalse(self.backup.status()["restore_points"][0]["verified"])

    def test_retention_does_not_hash_unrelated_scope(self):
        other = self.backup.snapshot(self.payload)
        other_path = self.backup.output / other["archive"]
        self.backup.cache.clear()  # cold bridge process
        payload = dict(self.payload, include_cluster=False)
        with patch.object(bridge, "file_digest", wraps=bridge.file_digest) as digest:
            first = self.backup.snapshot(payload)
            second = self.backup.snapshot(payload)
        self.assertNotIn(other_path, [call.args[0] for call in digest.call_args_list])
        self.assertTrue(other_path.exists())
        self.assertFalse((self.backup.output / first["archive"]).exists())
        self.assertTrue((self.backup.output / second["archive"]).exists())

    def test_invalid_fresh_archive_cannot_evict_previous(self):
        point = self.backup.snapshot(self.payload)
        actual = bridge.file_digest
        def fail_new(path):
            if path.name.startswith("restore-") and path.name != point["archive"]:
                return "0" * 64
            return actual(path)
        with patch.object(bridge, "file_digest", side_effect=fail_new):
            with self.assertRaises(ValueError):
                self.backup.snapshot(self.payload)
        self.assertTrue((self.backup.output / point["archive"]).exists())

    def make_watcher_archive(self, directory, name, member, *, sidecar=False):
        path = directory / name
        with tarfile.open(path, "w:gz") as archive:
            data = b"example"
            info = tarfile.TarInfo(member)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if sidecar:
            path.with_name(path.name + ".json").write_text(json.dumps({
                "archive": path.name, "sha256": bridge.file_digest(path)}))
        return path

    def test_read_only_watcher_status_and_cache(self):
        world = self.root / "watcher-world"
        cluster = self.root / "watcher-cluster"
        world.mkdir()
        cluster.mkdir()
        valid = self.make_watcher_archive(world, "ark-save-20261226T120000.000000000Z-"+"a"*24+".tar.gz",
                                          "TheIsland.ark", sidecar=True)
        legacy = self.make_watcher_archive(world, "ark-save-20261226T110000.000000000Z-"+"b"*24+".tar.gz",
                                           "TheIsland.ark")
        corrupt = world / ("ark-save-20261226T130000.000000000Z-"+"c"*24+".tar.gz")
        corrupt.write_bytes(b"not an archive")
        (world / ".partial").write_bytes(b"partial")
        transfer = self.make_watcher_archive(cluster, "ark-cluster-20261226T120000.000000Z-"+"d"*24+".tar.gz",
                                             "transfer", sidecar=True)
        self.backup.watcher_stores = self.backup.watcher_config({
            "maps":{"island":{"directory":str(world),"retain":25}},
            "cluster":{"directory":str(cluster),"retain":25}})
        result = self.backup.status()
        rows = result["watcher_scopes"]
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["sha256_count"], rows[0]["legacy_crc_count"], rows[0]["invalid_count"]), (1, 1, 1))
        self.assertEqual(rows[0]["latest_archive"], valid.name)
        self.assertEqual(rows[0]["latest_verification"], "sha256")
        self.assertEqual(rows[1]["latest_archive"], transfer.name)
        self.assertEqual(rows[1]["scope"], "independent-cluster")
        self.assertNotIn(str(self.root), json.dumps(rows))
        import ark_archive
        with patch.object(ark_archive, "verify", wraps=ark_archive.verify) as verify:
            self.backup.status()
            self.assertEqual([x.args[0] for x in verify.call_args_list], [corrupt])
            self.backup.status(force=True)
            self.assertEqual(verify.call_count, 5)
        valid.write_bytes(b"corrupt")
        self.assertEqual(self.backup.status()["watcher_scopes"][0]["latest_archive"], legacy.name)
        self.assertTrue(valid.exists() and corrupt.exists() and transfer.exists())

    def test_unavailable_watcher_and_invalid_configuration(self):
        missing = self.root / "missing"
        self.backup.watcher_stores = self.backup.watcher_config({
            "maps":{"island":{"directory":str(missing),"retain":25}}})
        self.assertFalse(self.backup.status()["watcher_scopes"][0]["available"])
        for bad in ({"maps":{"foreign":{"directory":str(missing),"retain":25}}},
                    {"maps":{"island":{"directory":str(self.source),"retain":25}}},
                    {"cluster":{"directory":str(self.spool),"retain":25}}):
            with self.assertRaises(ValueError):
                self.backup.watcher_config(bad)

    def test_controller_reports_watcher_inventory_separately(self):
        logs = []
        ctl = module.Controller(copy.deepcopy(CONFIG), FakeApi(), log=logs.append)
        client = BackupClient(ctl, self.root, module.atomic_write)
        row = {"scope": "independent-world", "map": "island", "available": True,
               "sha256_count": 1, "legacy_crc_count": 2, "invalid_count": 0, "retain": 25,
               "latest": "2026-12-26T12:00:00+00:00", "latest_archive": "example.tar.gz",
               "latest_verification": "sha256", "checked_at": "2026-12-26T12:01:00+00:00"}
        with patch.object(client, "request", return_value={"restore_points": [], "scopes": [], "watcher_scopes": [row]}) as request:
            client.status(force=True)
        request.assert_called_once_with("verify")
        self.assertTrue(any("Watcher island (independent-world): SHA-256=1 legacy-CRC=2" in line for line in logs))
        self.assertTrue(any("No on-demand bridge restore points" in line for line in logs))

    def test_explicit_verify_authenticated_request(self):
        self.backup.snapshot(self.payload)
        payload = dict(self.payload, action="verify", maps=[], include_cluster=False)
        path = self.spool / "requests" / (payload["id"]+".json")
        spool_write(path, json.dumps(envelope(payload, b"test-secret")).encode())
        with patch.object(bridge, "file_digest", wraps=bridge.file_digest) as digest:
            self.backup.process(path)
            digest.assert_called_once()
        data = verify_envelope(json.loads((self.spool / "responses" / path.name).read_bytes()), b"test-secret")
        self.assertTrue(data["ok"])
        self.assertTrue(data["restore_points"][0]["verified"])

    def test_unstable_and_stale_world_never_publish(self):
        self.payload["fresh_after"] = {"island": time.time() + 100}
        with self.assertRaises(ValueError):
            self.backup.snapshot(self.payload)
        self.payload["fresh_after"] = {}
        self.backup.sleep = lambda _: (self.source / "TheIsland.ark").write_bytes(b"new")
        with self.assertRaises(ValueError):
            self.backup.snapshot(self.payload)
        self.assertEqual(self.backup.metadata(), [])

    def test_coordinated_requires_offline_and_all_maps(self):
        self.payload["mode"] = "coordinated"
        self.backup.offline_check = lambda: False
        with self.assertRaises(ValueError):
            self.backup.snapshot(self.payload)
        self.backup.offline_check = lambda: True
        self.assertEqual(self.backup.snapshot(self.payload)["mode"], "coordinated")

    def test_auth_request_and_response(self):
        path = self.spool / "requests" / (self.payload["id"]+".json")
        spool_write(path, json.dumps(envelope(self.payload, b"wrong-secret")).encode())
        self.backup.process(path)
        response = self.spool / "responses" / path.name
        self.assertFalse(response.exists())
        spool_write(path, json.dumps(envelope(self.payload, b"test-secret")).encode())
        self.backup.process(path)
        result = verify_envelope(json.loads(response.read_bytes()), b"test-secret")
        self.assertTrue(result["verified"] and result["ok"])

    def test_world_stat_bridge_authenticated_roundtrip(self):
        config = copy.deepcopy(CONFIG)
        ctl = module.Controller(config, FakeApi(), log=lambda _: None)
        def process_sleep(_):
            for path in (self.spool / "requests").glob("*.json"):
                self.backup.process(path)
        client = BackupClient(ctl, self.root, module.atomic_write, sleep=process_sleep)
        with patch("ark_integrations.backup_settings", return_value={"enabled": True, "spool_path": str(self.spool), "timeout_seconds": 5}):
            stat = client.world_stat("island", timeout=5)
            self.assertEqual(stat["server_id"], "01234567")
            self.assertEqual(stat["world_file"], "TheIsland.ark")
            self.assertEqual(stat["stamp"]["size"], 5)
            self.assertNotIn("path", stat)
            with self.assertRaises(RuntimeError):
                client.world_stat("unknown", timeout=5)
            (self.source / "TheIsland.ark").unlink()
            with self.assertRaises(TransientMetadataError):
                client.world_stat("island", timeout=5)
            (self.source / "TheIsland.ark").mkdir()
            with self.assertRaises(RuntimeError) as error:
                client.world_stat("island", timeout=5)
            self.assertNotIsInstance(error.exception, TransientMetadataError)

    def test_world_stat_rejects_noncanonical_scope(self):
        request = dict(self.payload, action="world_stat", include_cluster=True)
        with self.assertRaises(ValueError):
            self.backup.check_request(request, request["id"])
        request = dict(request, include_cluster=False, maps=["../island"])
        with self.assertRaises(ValueError):
            self.backup.check_request(request, request["id"])

    def test_backup_client_roundtrip(self):
        config = copy.deepcopy(CONFIG)
        # Production spool paths are POSIX; use the local path via isolated settings mock.
        api = FakeApi()
        ctl = module.Controller(config, api, rcon=api, log=lambda _: None)
        def process_sleep(_):
            for path in (self.spool / "requests").glob("*.json"):
                self.backup.process(path)
        client = BackupClient(ctl, self.root, module.atomic_write, sleep=process_sleep)
        with patch("ark_integrations.backup_settings", return_value={"enabled":True,"spool_path":str(self.spool),"timeout_seconds":5}):
            self.assertTrue(client.snapshot(["island"], include_cluster=True))
            made = len(list((self.root / "archives").glob("*.tar.gz")))
            config["servers"]["island"]["id"] = "fedcba98"  # the bridge still has the old server
            self.assertFalse(client.snapshot(["island"], include_cluster=True))
            self.assertEqual(len(list((self.root / "archives").glob("*.tar.gz"))), made)

    def test_discord_dedup_and_no_mentions(self):
        config = copy.deepcopy(CONFIG)
        config["discord"] = {"enabled":True,"destinations":{"ops":["health_alert"]}}
        ctl = module.Controller(config, FakeApi(), log=lambda _: None)
        (self.root / "discord.ops.key").write_text("https://discord.com/api/webhooks/123/token")
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b""
        class Opener:
            def open(self, request, timeout):
                self.body = json.loads(request.data)
                self.agent = request.get_header('User-agent')
                return Response()
        opener = Opener()
        notifier = DiscordNotifier(ctl, self.root, opener=opener)
        event = {"kind":"health_alert","map":"island","reason":"@everyone"}
        self.assertEqual(notifier.publish(event), 1)
        self.assertEqual(notifier.publish(event), 0)
        self.assertEqual(notifier.publish({"kind":"health_state_changed"}), 0)
        name, content, settings = notifier.queue.get_nowait()
        notifier.deliver(name, content, settings)
        self.assertEqual(opener.body["allowed_mentions"], {"parse":[]})
        self.assertEqual(opener.agent, module.USER_AGENT)

    def test_backup_status_scope_and_corruption(self):
        first = self.backup.snapshot(self.payload)
        status = self.backup.status()
        self.assertEqual(status["scopes"][0]["retain"], 1)
        self.assertEqual(status["scopes"][0]["verified_count"], 1)
        self.assertEqual(status["scopes"][0]["latest"], first["created_at"])
        (self.backup.output / first["archive"]).write_bytes(b"corrupt")
        self.assertEqual(self.backup.status()["scopes"][0]["verified_count"], 0)

    def test_failed_partial_archive_does_not_evict_valid(self):
        first = self.backup.snapshot(self.payload)
        with patch.object(bridge, "verify_archive", side_effect=ValueError("test failure")):
            with self.assertRaises(ValueError):
                self.backup.snapshot(self.payload)
        self.assertTrue((self.backup.output / first["archive"]).exists())
        self.assertEqual(len(self.backup.metadata()), 1)
        self.assertEqual(list(self.backup.output.glob("*.partial")), [])

    def test_backup_timeout_and_unavailable_bridge(self):
        ctl = module.Controller(copy.deepcopy(CONFIG), FakeApi(), log=lambda _: None)
        now = [0]
        client = BackupClient(ctl, self.root, module.atomic_write, clock=lambda: now[0],
                              sleep=lambda n: now.__setitem__(0, now[0] + n))
        with patch("ark_integrations.backup_settings", return_value={"enabled": True, "spool_path": str(self.spool), "timeout_seconds": 5}):
            self.assertFalse(client.snapshot(["island"]))
            self.assertEqual(now[0], 5)
        with patch("ark_integrations.backup_settings", return_value={"enabled": True, "spool_path": str(self.root / "missing"), "timeout_seconds": 5}):
            self.assertFalse(client.snapshot(["island"]))

    def test_discord_severity_routing(self):
        config = copy.deepcopy(CONFIG)
        config["discord"] = {"enabled": True, "destinations": {"ops": {"events": ["*"], "min_severity": "warning"}}}
        ctl = module.Controller(config, FakeApi(), log=lambda _: None)
        notifier = DiscordNotifier(ctl, self.root)
        self.assertEqual(notifier.publish({"kind": "operation_completed"}), 0)
        self.assertEqual(notifier.publish({"kind": "schedule_deferred"}), 1)
        self.assertEqual(notifier.publish({"kind": "backup_failed"}), 1)
        self.assertEqual(notifier.publish({"kind": "test"}, test=True), 1)

    def test_manual_maintenance_discord_correlation_and_warning_outcomes(self):
        config = copy.deepcopy(CONFIG)
        config["discord"] = {"enabled": True, "destinations": {
            "ops": {"events": ["maintenance_*"], "min_severity": "warning"}}}
        ctl = module.Controller(config, FakeApi(), log=lambda _: None)
        notifier = DiscordNotifier(ctl, self.root, clock=lambda: 0)
        warning = {"kind": "maintenance_warning", "maps": ["island"], "seconds": 30,
                   "action": "restart", "maintenance_id": "job1", "broadcast_ok": True}
        self.assertEqual(notifier.publish(warning), 1)
        self.assertEqual(notifier.publish(warning), 0)
        self.assertEqual(notifier.publish({**warning, "maintenance_id": "job2"}), 1)
        self.assertEqual(notifier.publish({**warning, "broadcast_ok": False}), 1)
        self.assertEqual(notifier.publish({"kind": "maintenance_countdown", "maintenance_id": "job1"}), 1)
        self.assertEqual(notifier.publish({"kind": "maintenance_failed", "maintenance_id": "job1"}), 1)
        self.assertEqual(notifier.publish({"kind": "maintenance_completed", "maintenance_id": "job1"}), 0)
        messages = [notifier.queue.get_nowait()[1] for _ in range(5)]
        self.assertIn("maintenance_id: job1", messages[0])
        self.assertIn("broadcast_ok: True", messages[0])
        self.assertIn("maintenance_id: job2", messages[1])
        self.assertIn("broadcast_ok: False", messages[2])
        self.assertIn("WARNING | maintenance countdown", messages[3])
        self.assertIn("ERROR | maintenance failed", messages[4])

    def test_discord_rate_limit_blocks_early_retry(self):
        config = copy.deepcopy(CONFIG)
        config["discord"] = {"enabled": True, "destinations": {"ops": ["*"]}}
        ctl = module.Controller(config, FakeApi(), log=lambda _: None)
        (self.root / "discord.ops.key").write_text("https://discord.com/api/webhooks/123/token")
        class Opener:
            calls = 0
            def open(self, request, timeout):
                self.calls += 1
                raise urllib.error.HTTPError(request.full_url, 429, "rate limited", {"Retry-After": "120"}, None)
        opener = Opener()
        notifier = DiscordNotifier(ctl, self.root, opener=opener, clock=lambda: 0)
        notifier.publish({"kind": "backup_failed"})
        name, content, settings = notifier.queue.get_nowait()
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                notifier.deliver(name, content, settings)
        self.assertEqual(opener.calls, 1)
        self.assertEqual(notifier.next_send[name], 120)

    def test_panel_and_bridge_user_agent(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return b'{"attributes":{"current_state":"offline"}}'
        class Opener:
            def open(self, request, timeout):
                self.agent = request.get_header("User-agent")
                return Response()
        opener = Opener()
        (self.root / "api.key").write_text("test-key")
        api = module.ApiClient("https://panel.example.invalid", self.root / "api.key")
        api.opener = opener
        self.assertEqual(api.state("01234567"), "offline")
        self.assertEqual(opener.agent, module.USER_AGENT)
        self.backup.config.update(panel_url="https://panel.example.invalid", panel_read_key_file=str(self.root / "api.key"))
        with patch.object(bridge.urllib.request, "build_opener", return_value=opener):
            self.assertTrue(self.backup.all_offline())
        self.assertEqual(opener.agent, module.USER_AGENT)

    def make_notifier(self, opener):
        config = copy.deepcopy(CONFIG)
        config["discord"] = {"enabled": True, "destinations": {"ops": ["*"]}, "min_interval_seconds": 0}
        logs = []
        ctl = module.Controller(config, FakeApi(), log=logs.append)
        (self.root / "discord.ops.key").write_text("https://discord.com/api/webhooks/123/token")
        return DiscordNotifier(ctl, self.root, opener=opener), logs

    def test_discord_close_drains_queued_notifications(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *a): return b""
        class Opener:
            calls = 0
            def open(self, req, timeout):
                self.calls += 1
                return Response()
        opener = Opener()
        notifier, logs = self.make_notifier(opener)
        for i in range(3):
            notifier.publish({"kind": "operation_failed", "reason": str(i)})
        notifier.start()
        notifier.close()
        self.assertEqual(opener.calls, 3)
        self.assertEqual(notifier.queue.unfinished_tasks, 0)
        self.assertEqual(notifier.publish({"kind": "test"}, test=True), 0)
        self.assertFalse(any("deadline reached" in line for line in logs))

    def test_discord_close_is_bounded_even_if_opener_stalls(self):
        entered, release = threading.Event(), threading.Event()
        class Opener:
            def open(self, req, timeout):
                entered.set()
                release.wait(5)
                raise TimeoutError()
        notifier, logs = self.make_notifier(Opener())
        notifier.publish({"kind": "operation_failed"})
        notifier.start()
        try:
            self.assertTrue(entered.wait(2))
            with patch("ark_integrations.DISCORD_DRAIN_SECONDS", 0.1):
                started = time.monotonic()
                notifier.close()
                self.assertLess(time.monotonic() - started, 1)
            self.assertTrue(notifier.stop_event.is_set())
            self.assertTrue(any("delivery unconfirmed" in line for line in logs))
        finally:
            release.set()
            notifier.thread.join(timeout=2)

    def test_shutdown_failed_event_and_guard(self):
        ctl = module.Controller(copy.deepcopy(CONFIG), FakeApi(), log=lambda _: None)
        events = []
        ctl.event_sink = events.append
        guard = self.root / ".shutdown-incomplete"
        with patch.object(ctl, "run_target", return_value=False):
            module.shutdown_maps(ctl, guard)
        self.assertTrue(guard.exists())
        self.assertEqual(events[-1]["kind"], "shutdown_failed")
        self.assertEqual(events[-1]["maps"], ["island", "ragnarok"])
        self.assertEqual(module.DiscordNotifier(ctl, self.root).publish(events[-1]), 0)
        with patch.object(ctl, "run_target", return_value=True):
            module.shutdown_maps(ctl, guard)
        self.assertFalse(guard.exists())

    def test_discord_failure_does_not_break_game_operation(self):
        api = FakeApi()
        ctl = module.Controller(copy.deepcopy(CONFIG), api, rcon=api, log=lambda _: None)
        def fail(_): raise RuntimeError("notification failed")
        ctl.event_sink = fail
        self.assertTrue(ctl.run_target("save","all"))

if __name__ == "__main__":
    unittest.main()
