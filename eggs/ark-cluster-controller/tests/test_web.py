import gzip
import base64
import http.client
import ipaddress
import json
import pathlib
import re
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ark_web import WebConsole, event_text, load_settings
import build_egg
from build_egg import build, HERE


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.t = 0
        specs = {"island": {"id": "one"}, "fjordur": {"id": "two"}}
        self.ctl = SimpleNamespace(lock=threading.RLock(), enabled=True, manual_maintenance_pending=False,
                                   servers=specs, config={"players": {"enabled": True}}, clock=lambda: 0,
                                   intent_snapshot=lambda: (0, {}),
                                   save_verifier=SimpleNamespace(lock=threading.Lock(), records={}),
                                   selected=lambda target: list(specs) if target == "all" else [target],
                                   sid=lambda name: specs[name]["id"], state=lambda name: "running" if name == "island" else "offline",
                                   run=lambda action, names: self.calls.append((action, names)) or True)
        monitor = SimpleNamespace(lock=threading.Lock(), records={})
        self.web = WebConsole(self.ctl, monitor, pathlib.Path(self.tmp.name) / "guard", {}, clock=lambda: self.t)

    def wait(self):
        for _ in range(100):
            if self.web.job and self.web.job["state"] != "running":
                return
            time.sleep(.01)
        self.fail("Job did not finish")

    def test_stop_requires_confirmation(self):
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all")
        c = self.web.prepare_stop("all")
        self.assertEqual(c["phrase"], "STOP ALL")
        self.web.submit("stop", "all", c["token"], c["phrase"])
        self.wait()
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        self.assertEqual(self.calls, [("stop", ["island", "fjordur"])])

    def test_stop_refused_without_player_awareness(self):
        c = self.web.prepare_stop("all")
        self.assertTrue(self.web.snapshot()["stop_protected"])
        self.ctl.config = {}  # player awareness defaults to disabled
        self.assertFalse(self.web.snapshot()["stop_protected"])
        with self.assertRaisesRegex(ValueError, "player awareness is disabled"):
            self.web.prepare_stop("all")
        with self.assertRaisesRegex(ValueError, "player awareness is disabled"):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        # Disabled between acceptance and execution.
        self.web.job = {"id": "x", "action": "stop", "target": "all", "state": "running"}
        self.web.execute("x", "stop", "all", self.web.roster("all"))
        self.assertEqual(self.web.job["state"], "failed")
        self.assertFalse(self.calls)
        self.web.submit("save", "all")
        self.wait()
        self.assertEqual(self.calls, [("save", ["island"])])

    def test_expired_and_changed_roster(self):
        c = self.web.prepare_stop("all")
        self.t = 61
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        c = self.web.prepare_stop("all")
        self.ctl.servers["island"]["id"] = "new"
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        self.assertFalse(self.calls)

    def test_readonly_and_pending(self):
        self.ctl.enabled = False
        with self.assertRaises(ValueError):
            self.web.submit("start", "all")
        self.ctl.enabled = True
        self.ctl.manual_maintenance_pending = True
        with self.assertRaises(ValueError):
            self.web.prepare_stop("all")

    def test_save_only_running(self):
        self.web.submit("save", "all")
        self.wait()
        self.assertEqual(self.calls, [("save", ["island"])])

    def test_raw_events_not_exposed(self):
        self.web.publish({"kind": "save_verified", "map": "island", "reason": "SECRET"})
        self.assertNotIn("SECRET", str(self.web.snapshot()))
        self.assertIsNone(event_text({"kind": "arbitrary", "message": "SECRET"}))

    def test_default_disabled(self):
        self.assertIsNone(load_settings(self.tmp.name))

    def test_http_auth_and_origin(self):
        self.web.settings = {"bind": "127.0.0.1", "port": 0, "host": "localhost", "origin": "https://localhost",
                             "clients": {ipaddress.IPv4Address("127.0.0.1")}, "authorization": "Basic test"}
        self.web.start()
        self.addCleanup(self.web.close)
        port = self.web.httpd.server_address[1]
        def request(method, path, headers, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request(method, path, body=body, headers=headers)
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()
        auth = {"Host": "localhost", "Authorization": "Basic test"}
        self.assertEqual(request("GET", "/api/state", {"Host": "localhost"})[0], 401)
        self.assertEqual(request("GET", "/api/state", {**auth, "Host": "evil"})[0], 403)
        status, body = request("GET", "/api/state", auth)
        self.assertEqual(status, 200)
        csrf = json.loads(body)["csrf"]
        post = {**auth, "Content-Type": "application/json", "X-CSRF-Token": csrf}
        msg = '{"action":"stop","target":"all"}'
        self.assertEqual(request("POST", "/api/action", {**post, "Origin": "https://evil"}, msg)[0], 403)
        self.assertEqual(request("POST", "/api/action", {**post, "Origin": "https://localhost"}, msg)[0], 409)
        self.assertFalse(self.calls)

    def test_egg_payloads(self):
        script = build()["scripts"]["installation"]["script"]
        self.assertLess(len(script.encode()), 65535)
        payloads = re.findall(r'base64 -d > "\$tmp/([^"/]+)\.gz" <<\'B64\'\n([^\n]+)\nB64', script)
        self.assertEqual(len(payloads), 6)
        for name, encoded in payloads:
            self.assertEqual(gzip.decompress(base64.b64decode(encoded)), (HERE / name).read_text(encoding="utf-8").encode())

    def test_egg_check_ignores_compression_but_not_content(self):
        def recompress(script, change=lambda raw: raw):
            return re.sub(r"(?<=<<'B64'\n)([^\n]+)(?=\nB64)", lambda m: base64.b64encode(
                gzip.compress(change(gzip.decompress(base64.b64decode(m[1]))), compresslevel=1)).decode(), script)
        egg = build()
        dest = pathlib.Path(self.tmp.name) / "egg.json"
        with patch.object(build_egg, "DEST", dest):
            self.assertFalse(build_egg.in_sync(egg))
            other = json.loads(json.dumps(egg))
            installation = other["scripts"]["installation"]
            original = installation["script"]
            installation["script"] = recompress(original)
            self.assertNotEqual(installation["script"], original)
            dest.write_text(json.dumps(other))
            self.assertTrue(build_egg.in_sync(egg))
            installation["script"] = recompress(original, lambda raw: raw + b"# changed")
            dest.write_text(json.dumps(other))
            self.assertFalse(build_egg.in_sync(egg))


if __name__ == "__main__":
    unittest.main()
