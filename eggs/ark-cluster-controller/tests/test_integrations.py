import copy
import hashlib
import importlib.util
import json
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_controller import CONFIG, FakeApi, module
from ark_integrations import BackupClient, DiscordNotifier, envelope, verify_envelope, spool_write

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

    def test_discord_failure_does_not_break_game_operation(self):
        api = FakeApi()
        ctl = module.Controller(copy.deepcopy(CONFIG), api, rcon=api, log=lambda _: None)
        def fail(_): raise RuntimeError("notification failed")
        ctl.event_sink = fail
        self.assertTrue(ctl.run_target("save","all"))

if __name__ == "__main__":
    unittest.main()
