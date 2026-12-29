import base64
import http.client
import http.server
import ipaddress
import json
import lzma
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ark_web import BoundedServer, RejectionLog, WebConsole, event_text, load_settings
import build_egg
from build_egg import build, HERE


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.said = []
        self.sources = []
        self.t = 0
        specs = {"island": {"id": "one"}, "fjordur": {"id": "two"}}
        self.ctl = SimpleNamespace(lock=threading.RLock(), enabled=True, manual_maintenance_pending=False,
                                   servers=specs, config={"players": {"enabled": True}}, clock=lambda: 0,
                                   intent_snapshot=lambda: (0, {}),
                                   save_verifier=SimpleNamespace(lock=threading.Lock(), records={}),
                                   selected=lambda target: list(specs) if target == "all" else [target],
                                   sid=lambda name: specs[name]["id"], state=lambda name: "running" if name == "island" else "offline",
                                   say=lambda message: self.said.append(message),
                                   run=lambda action, names, *, source: self.sources.append(source) or self.calls.append((action, names)) or True)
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
        self.assertEqual(self.sources, ["web"])
        self.assertIn("Web console: stop requested for island, fjordur", self.said)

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

    def test_every_controller_event_is_translated(self):
        # Scan the source, so a new event cannot silently miss the dashboard.
        prefixes = {"schedule_": ("claimed", "deferred", "countdown", "completed", "failed", "skipped"),
                    "maintenance_": ("cancelled", "failed", "completed"),
                    "save_verification_": ("failed", "timeout")}
        ignored = {"health_state_changed", "health_alert_suppressed"}  # visible in map status
        kinds = {"operation_failed", "operation_completed"}
        for name in ("controller.py", "ark_maintenance.py", "ark_integrations.py", "ark_save_verification.py"):
            source = (HERE / name).read_text(encoding="utf-8")
            for kind, dynamic in re.findall(r'\bemit\(\s*"([a-z_]+)"(\s*\+)?', source):
                kinds |= {kind + suffix for suffix in prefixes[kind]} if dynamic else {kind}
        self.assertGreater(len(kinds), 20)
        for kind in sorted(kinds - ignored):
            rendered = event_text({"kind": kind, "action": "stop", "reason": "SECRET"})
            self.assertIsNotNone(rendered, f"{kind} has no dashboard message")
            if kind.endswith(("_failed", "_timeout")):
                self.assertEqual(rendered[1], "error", kind)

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
        self.assertEqual(self.said, [])  # normal browser probe is not a failed login
        self.assertEqual(request("GET", "/api/state", {**auth, "Authorization": "Basic SECRET"})[0], 401)
        self.assertEqual(request("GET", "/api/state", {**auth, "Host": "evil"})[0], 403)
        self.assertEqual(self.said, ["Web request rejected: invalid credentials; client 127.0.0.1",
                                     "Web request rejected: Host header does not match origin; client 127.0.0.1"])
        status, body = request("GET", "/api/state", auth)
        self.assertEqual(status, 200)
        csrf = json.loads(body)["csrf"]
        post = {**auth, "Content-Type": "application/json", "X-CSRF-Token": csrf}
        msg = '{"action":"stop","target":"all"}'
        self.assertEqual(request("POST", "/api/action", {**post, "Origin": "https://evil"}, msg)[0], 403)
        self.assertEqual(request("POST", "/api/action", {**post, "Origin": "https://localhost"}, msg)[0], 409)
        self.assertFalse(self.calls)

    def test_rejection_log_is_bounded(self):
        now = [0]
        log = RejectionLog(self.said.append, clock=lambda: now[0])
        for _ in range(100):
            log("invalid credentials", "10.0.0.1")
        self.assertEqual(len(self.said), 6)
        log("connection limit reached", "10.0.0.2")
        self.assertEqual(len(self.said), 7)
        now[0] = 60
        log("invalid credentials", "10.0.0.1")
        self.assertIn("95 similar rejections suppressed", self.said[-1])

    def bounded(self, clients, **options):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(204)
                self.end_headers()

        server = BoundedServer(("127.0.0.1", 0), Handler, clients=clients, say=self.said.append, **options)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def connect(self, server):
        sock = socket.create_connection(server.server_address, timeout=3)
        self.addCleanup(sock.close)
        return sock

    def eventually(self, check):
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if check():
                return
            time.sleep(.01)
        self.fail("Condition not reached")

    def closed(self, sock):
        try:
            return sock.recv(1) == b""
        except ConnectionError:
            return True

    def test_unlisted_client_never_gets_a_thread(self):
        server = self.bounded({ipaddress.IPv4Address("10.0.0.1")})
        with patch.object(server, "process_request") as process:
            self.assertTrue(self.closed(self.connect(server)))
        process.assert_not_called()

    def test_connection_limit_and_total_deadline(self):
        now = [0]
        server = self.bounded({ipaddress.IPv4Address("127.0.0.1")}, limit=2, seconds=15, clock=lambda: now[0])
        slow = [self.connect(server) for _ in range(2)]
        self.eventually(lambda: len(server.deadlines) == 2)
        self.assertTrue(self.closed(self.connect(server)))  # third connection refused
        now[0] = 14
        for sock in slow:
            sock.sendall(b"G")  # progress must not extend the deadline
        time.sleep(.1)
        self.assertEqual(len(server.deadlines), 2)
        now[0] = 15
        self.eventually(lambda: not server.deadlines)
        for sock in slow:
            self.assertTrue(self.closed(sock))
        sock = self.connect(server)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        self.assertIn(b"204", sock.recv(100))
        self.eventually(lambda: not server.deadlines)
        self.assertFalse(self.said)

    def test_egg_payloads(self):
        script = build()["scripts"]["installation"]["script"]
        self.assertLess(len(script.encode()), 65535)
        payloads = build_egg.PAYLOAD.findall(script)
        self.assertEqual(len(payloads), 1)
        self.assertEqual(build_egg.unpack(payloads[0]),
                         {name: (HERE / name).read_text(encoding="utf-8").encode() for name in build_egg.MODULES})

    @unittest.skipUnless(all(shutil.which(tool) for tool in ("sh", "unxz", "tar", "base64", "sha256sum")), "POSIX tools")
    def test_installer_script_installs_and_preserves(self):
        script = build()["scripts"]["installation"]["script"].replace("cd /mnt/server\n", "")
        root = pathlib.Path(self.tmp.name)
        def install(text):
            return subprocess.run(["sh"], input=text.encode(), cwd=root, capture_output=True, timeout=30)
        self.assertEqual(install(script).returncode, 0)
        for name in build_egg.MODULES:
            self.assertEqual((root / name).read_bytes(), (HERE / name).read_text(encoding="utf-8").encode())
        (root / "controller.json").write_text("custom")
        (root / "controller.py").write_text("old")
        (root / "webui.key").write_text("key")
        self.assertEqual(install(script).returncode, 0)
        self.assertEqual((root / "controller.json").read_text(), "custom")
        self.assertEqual((root / "webui.key").stat().st_mode & 0o777, 0o600)
        self.assertIn("old", [path.read_text() for path in root.glob("controller.py.pre-install.*.bak")])
        # A damaged payload must never replace installed modules.
        (root / "controller.py").write_text("working")
        checksum = re.search(r"[0-9a-f]{64}(?=  controller\.py)", script)[0]
        self.assertNotEqual(install(script.replace(checksum, "0" * 64)).returncode, 0)
        self.assertEqual((root / "controller.py").read_text(), "working")

    def test_egg_check_ignores_compression_but_not_content(self):
        def recompress(script, change=lambda raw: raw):
            return build_egg.PAYLOAD.sub(lambda m: base64.b64encode(
                lzma.compress(change(lzma.decompress(base64.b64decode(m[1]))), preset=0)).decode(), script)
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
            installation["script"] = recompress(original, lambda raw: raw.replace(b"import json", b"import jsox", 1))
            dest.write_text(json.dumps(other))
            self.assertFalse(build_egg.in_sync(egg))


if __name__ == "__main__":
    unittest.main()
