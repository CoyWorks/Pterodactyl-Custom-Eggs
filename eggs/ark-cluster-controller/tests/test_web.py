import base64
import http.client
import http.server
import ipaddress
import json
import pathlib
import re
import socket
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import paths
from ark_journal import Journal
from ark_paths import locate, make_folders
from ark_web import BoundedServer, RejectionLog, WebConsole, event_text, load_settings, start_web


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.said = []
        self.sources = []
        self.forced = []
        self.t = 0
        specs = {"island": {"id": "one"}, "fjordur": {"id": "two"}}
        self.ctl = SimpleNamespace(lock=threading.RLock(), enabled=True, manual_maintenance_pending=False, update_available=None, reserved=lambda: self.ctl.manual_maintenance_pending,
                                   servers=specs, config={"players": {"enabled": True}}, clock=lambda: 0,
                                   intent_snapshot=lambda: (0, {}),
                                   journal=Journal(say=self.said.append), active=None, update_pending=lambda: False,
                                   save_verifier=SimpleNamespace(lock=threading.Lock(), records={}),
                                   selected=lambda target: list(specs) if target == "all" else [target],
                                   sid=lambda name: specs[name]["id"], state=lambda name: "running" if name == "island" else "offline",
                                   say=lambda message: self.said.append(message),
                                   run=lambda action, names, *, source, force_players=False: self.sources.append(source) or self.forced.append(force_players) or self.calls.append((action, names)) or True)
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
        c = self.web.prepare("stop", "all")
        self.assertEqual(c["phrase"], "STOP ALL")
        self.web.submit("stop", "all", c["token"], c["phrase"])
        self.wait()
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        self.assertEqual(self.calls, [("stop", ["island", "fjordur"])])
        self.assertEqual(self.sources, ["web"])
        self.assertIn("Web console: stop requested for island, fjordur", self.said)

    def test_force_is_explicit_and_needs_the_same_confirmation(self):
        with self.assertRaises(ValueError):
            self.web.submit("stop", "island", force=True)
        c = self.web.prepare("stop", "island")
        self.assertEqual((c["phrase"], c["maps"]), ("STOP", ["island"]))
        with self.assertRaises(ValueError):  # the token belongs to one selection
            self.web.submit("stop", "fjordur", c["token"], c["phrase"])
        for action, force in (("start", True), ("save", True), ("stop", 1), ("stop", "true")):
            with self.subTest(action=action, force=force), self.assertRaises(ValueError):
                self.web.submit(action, "island", force=force)
        for force in (False, True):
            c = self.web.prepare("stop", "island")
            self.web.submit("stop", "island", c["token"], c["phrase"], force=force)
            self.wait()
        self.assertEqual(self.forced, [False, True])
        self.assertIn("Web console: forced stop requested for island", self.said)
        self.assertEqual(event_text({"kind": "operation_completed", "action": "stop", "mode": "forced"})[0], "Forced stop request completed")

    def test_restart_confirms_and_skips_offline_maps(self):
        for action in ("start", "save", "backup", None):
            with self.assertRaises(ValueError):
                self.web.prepare(action, "all")
        c = self.web.prepare("stop", "all")
        with self.assertRaises(ValueError):  # a confirmation for stop is not one for restart
            self.web.submit("restart", "all", c["token"], c["phrase"])
        c = self.web.prepare("restart", "all")
        self.assertEqual(c["phrase"], "RESTART ALL")
        self.web.submit("restart", "all", c["token"], c["phrase"], force=True)
        self.wait()
        self.assertEqual((self.calls, self.forced), ([("restart", ["island"])], [True]))
        c = self.web.prepare("restart", "fjordur")  # went offline after the page was loaded
        self.web.submit("restart", "fjordur", c["token"], c["phrase"])
        self.wait()
        self.assertEqual(len(self.calls), 1)
        self.ctl.state = lambda name: "stopping"
        c = self.web.prepare("restart", "island")
        self.web.submit("restart", "island", c["token"], c["phrase"])
        self.wait()
        self.assertEqual((len(self.calls), self.web.job["state"]), (1, "failed"))

    def test_stop_refused_without_player_awareness(self):
        c = self.web.prepare("stop", "all")
        self.assertTrue(self.web.snapshot()["stop_protected"])
        self.ctl.config = {}  # player awareness defaults to disabled
        self.assertFalse(self.web.snapshot()["stop_protected"])
        with self.assertRaisesRegex(ValueError, "player awareness is disabled"):
            self.web.prepare("stop", "all")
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
        c = self.web.prepare("stop", "all")
        self.t = 61
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", c["token"], c["phrase"])
        c = self.web.prepare("stop", "all")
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
            self.web.prepare("stop", "all")

    def test_broadcast(self):
        sent = []
        self.ctl.announce = lambda names, message, *, source: sent.append((names, message, source)) or True
        with self.assertRaises(ValueError):
            self.web.submit("broadcast", "all")
        self.web.submit("broadcast", "island", message="Hi")
        self.wait()
        self.assertEqual(sent, [(["island"], "Hi", "web")])
        self.assertFalse(self.calls)
        self.ctl.enabled = False
        with self.assertRaises(ValueError):
            self.web.submit("broadcast", "all", message="Hi")

    def test_start_failure_names_the_reason_without_secrets(self):
        root = pathlib.Path(self.tmp.name)
        make_folders(root)
        locate(root, "webui.json").write_text('{"enabled": true}')
        key = locate(root, "webui.key")
        for content, expected in ((b"hunter2", "exactly 64 characters"), (b"hunter2\xff", "unreadable characters")):
            key.write_bytes(content)
            key.chmod(0o600)
            self.assertIsNone(start_web(self.ctl, None, None, root))
            self.assertIn(expected, self.said[-1])
            self.assertNotIn("hunter2", self.said[-1])
        locate(root, "webui.json").write_text('{"enabled": true,}')
        self.assertIsNone(start_web(self.ctl, None, None, root))
        self.assertIn("not valid JSON (line 1)", self.said[-1])

    def test_status_page_is_complete_and_free_of_internal_details(self):
        self.ctl.update_pending = lambda: False
        self.ctl.config = {"panel_url": "https://SECRET.example", "servers": {
            "island": {"id": "SECRETid", "rcon_host": "SECRET", "rcon_port": 1}, "center": {"id": "x", "enabled": False}},
            "players": {"enabled": True}, "discord": {"enabled": True, "destinations": {"hiddenname": ["*"]}},
            "scheduler": {"enabled": True, "schedules": [
                {"name": "off", "action": "save", "target": "all", "time": "05:00", "timezone": "UTC", "days": [1], "enabled": False},
                {"name": "daily", "action": "restart", "target": "island", "time": "05:00", "timezone": "Europe/Amsterdam",
                 "days": [1, 2, 3, 4, 5, 6, 7]}]}}
        page = self.web.status_page()
        self.assertNotIn("SECRET", json.dumps(page))
        self.assertNotIn("hiddenname", json.dumps(page))
        rows = {row["label"]: row for group in page["groups"] for row in group["rows"]}
        self.assertEqual(rows["Maps"]["value"], "1 enabled of 2")
        self.assertEqual(rows["Player check before stop"]["level"], "success")
        self.assertEqual(rows["Health monitoring"]["level"], "warning")
        self.assertEqual([item["name"] for item in page["schedules"]], ["daily", "off"])
        self.assertIsNone(page["schedules"][1]["next"])
        self.assertTrue(page["schedules"][0]["next"].endswith("+00:00"))
        self.web.scheduler = SimpleNamespace(pending={"a": 1}, failed=True)
        self.ctl.enabled = False
        page = self.web.status_page()
        rows = {row["label"]: row["value"] for group in page["groups"] for row in group["rows"]}
        self.assertIn("waiting", rows["Maintenance"])
        self.assertIn("Read-only", rows["Mode"])
        self.assertIn("Stopped", rows["Scheduler"])
        self.assertIsNone(page["schedules"][0]["next"])

    def test_prepared_update_blocks_actions(self):
        self.ctl.reserved = lambda: True
        for action in ("start", "save"):
            with self.assertRaisesRegex(ValueError, "update is pending"):
                self.web.submit(action, "all")
        with self.assertRaisesRegex(ValueError, "update is pending"):
            self.web.prepare("stop", "all")
        self.assertFalse(self.web.snapshot()["live"])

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
        for name in ("ark_controller.py", "ark_maintenance.py", "ark_integrations.py", "ark_save_verification.py", "ark_recovery.py", "ark_settings_edit.py", "ark_profiles.py", "ark_player_list.py"):
            source = (paths.APP / name).read_text(encoding="utf-8")
            for kind, dynamic in re.findall(r'\bemit\(\s*"([a-z_]+)"(\s*\+)?', source):
                kinds |= {kind + suffix for suffix in prefixes[kind]} if dynamic else {kind}
        self.assertGreater(len(kinds), 20)
        for kind in sorted(kinds - ignored):
            rendered = event_text({"kind": kind, "action": "stop", "reason": "SECRET"})
            self.assertIsNotNone(rendered, f"{kind} has no dashboard message")
            if kind.endswith(("_failed", "_timeout")):
                self.assertEqual(rendered[1], "error", kind)

    def test_history_pages_and_feed_after_restart(self):
        for number in range(120):
            self.ctl.journal.event({"kind": "save_verified", "map": "island", "reason": "SECRET"})
        self.ctl.journal.event({"kind": "operation_failed", "action": "stop", "maps": ["fjordur"], "source": "web"}, "error")
        self.ctl.journal.event({"kind": "health_state_changed", "map": "island", "previous": "offline", "status": "<b>"})
        self.ctl.journal.event({"kind": "not_translated"})
        page, sizes = self.web.history(""), []
        self.assertEqual(page["events"][0]["message"], "Map state: offline → unknown")
        self.assertEqual((page["events"][1]["message"], page["events"][1]["source"]), ("Stop failed or refused", "web"))
        self.assertNotIn("SECRET", json.dumps(page))
        while True:
            sizes.append(len(page["events"]))
            if not page["before"]:
                break
            page = self.web.history(f"before={page['before']}")
        self.assertEqual(sum(sizes), 122)
        self.assertEqual([e["targets"] for e in self.web.history("problems=1&map=fjordur")["events"]], [["fjordur"]])
        web = WebConsole(self.ctl, None, None, {})
        self.assertEqual(web.events[-1]["message"], "Stop failed or refused")
        self.assertEqual(len(web.events), 98)  # the last 100 events, without the two that are only in the history

    def test_refused_access_is_recorded_and_repeated_attempts_notify_once(self):
        sent = []
        self.ctl.emit = lambda kind, **data: sent.append((kind, data["reason"]))
        for _ in range(50):
            self.web.rejected("invalid credentials", "10.0.0.1")
        stored = self.ctl.journal.events()
        self.assertEqual([x["kind"] for x in stored], ["web_denied"] * RejectionLog.LINES)
        self.assertNotIn("10.0.0.1", json.dumps(stored))
        self.assertEqual(sent, [("web_denied", "repeated: invalid credentials")])

    def test_map_details_are_shown_only_while_fresh(self):
        spec = self.ctl.servers["island"]
        self.ctl.config["health"] = {"enabled": True, "stale_after_seconds": 180}
        self.web.inventory = SimpleNamespace(view=lambda: {"memory": {"island": 12288}})
        record = {"spec": spec, "intent": None, "settings": {"enabled": True, "stale_after_seconds": 180}, "sample_time": 0, "panel_state": "running",
                  "status": "ready", "players": 2, "players_at": "t", "metrics": {"cpu_absolute": 41.6, "memory_bytes": 5 * 1024 ** 3, "uptime": 7200000}}
        self.web.monitor.records["island"] = record
        row = self.web.snapshot()["maps"][0]
        self.assertEqual([row[x] for x in ("players", "cpu", "memory", "memory_limit", "uptime")], [2, 42, 5120, 12288, 120])
        record["metrics"] = {"cpu_absolute": None}
        self.assertIsNone(self.web.snapshot()["maps"][0]["cpu"])
        self.ctl.clock = lambda: 999
        row = self.web.snapshot()["maps"][0]
        self.assertEqual([row[x] for x in ("state", "players", "cpu", "uptime")], ["unknown", None, None, None])

    def test_stop_after_a_countdown(self):
        queued, running = [], []
        self.web.scheduler = SimpleNamespace(
            pending={}, failed=False, countdown=lambda: running[0] if running else None, cancel_manual=lambda: bool(running and running.pop()),
            queue_manual=lambda *args, **options: queued.append((args, options)) or True)
        for options in ({"delay": 7}, {"delay": -60}, {"delay": True}, {"delay": "300"}):
            c = self.web.prepare("stop", "all")
            with self.subTest(options), self.assertRaises(ValueError):
                self.web.submit("stop", "all", c["token"], c["phrase"], **options)
        with self.assertRaises(ValueError):
            self.web.submit("start", "all", delay=300)
        with self.assertRaises(ValueError):
            self.web.submit("stop", "all", delay=300)  # still needs the confirmation
        c = self.web.prepare("stop", "all")
        self.web.submit("stop", "all", c["token"], c["phrase"], delay=300)
        self.wait()
        self.assertEqual(queued, [(("stop", "all", 300), {"names": ["island"], "source": "web"})])  # fjordur is offline
        self.assertEqual(self.calls, [])

        def refuse(*_, **__):
            raise ValueError("Scheduled maintenance is pending")
        self.web.scheduler.queue_manual = refuse
        c = self.web.prepare("restart", "island")
        self.web.submit("restart", "island", c["token"], c["phrase"], delay=60)
        self.wait()
        self.assertIn("Countdown not started: Scheduled maintenance is pending", self.web.snapshot()["events"][-1]["message"])
        with self.assertRaises(ValueError):
            self.web.cancel_countdown()
        running.append({"action": "stop", "maps": ["island"], "seconds": 9})
        self.assertEqual(self.web.snapshot()["countdown"]["seconds"], 9)
        self.assertEqual(self.web.cancel_countdown(), {"accepted": True})

    def test_reason_operation_and_next_schedule(self):
        self.assertIsNone(self.web.snapshot()["blocked"])
        self.ctl.active = {"action": "stop", "maps": ["island"], "source": "scheduler", "started": 0}
        self.assertEqual(self.web.snapshot()["active"], {"action": "stop", "maps": ["island"], "started": "1970-01-01T00:00:00+00:00"})
        self.ctl.config["servers"] = self.ctl.servers
        self.ctl.config["scheduler"] = {"enabled": True, "schedules": [
            {"name": "nightly", "action": "restart", "target": "island", "time": "05:00", "timezone": "UTC", "days": [1, 2, 3, 4, 5, 6, 7]}]}
        self.web.scheduler = SimpleNamespace(pending={}, failed=False, countdown=lambda: None)
        state = self.web.snapshot()
        self.assertEqual((state["next"]["action"], state["next"]["at"][-14:]), ("restart", "05:00:00+00:00"))
        self.web.scheduler.pending["x"] = {"schedule": {"action": "stop", "target": "all"}}
        self.assertEqual(self.web.snapshot()["next"], {"action": "stop", "target": "all", "at": None})
        self.ctl.enabled = False
        state = self.web.snapshot()
        self.assertIn("Read-only", state["blocked"])
        self.assertIsNone(state["next"])

    def test_pages_work_through_the_real_start(self):
        """Every page is served by a console that was wired by start_web itself."""
        root = pathlib.Path(self.tmp.name)
        make_folders(root)
        key = locate(root, "webui.key")
        key.write_text("ab" * 32)
        key.chmod(0o600)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        locate(root, "webui.json").write_text(json.dumps({"enabled": True, "bind": "127.0.0.1", "port": port, "origin": f"http://127.0.0.1:{port}",
                                                          "allowed_clients": ["127.0.0.1"]}))
        self.ctl.event_sink = None
        self.ctl.config["servers"] = self.ctl.servers
        result = {"at": 0, "maps": ["island"], "errors": {}, "rows": [], "warnings": {}, "missing": {}, "unread": []}
        reader = SimpleNamespace(read=lambda *, refresh: result)
        inventory = SimpleNamespace(view=lambda: {"at": None, "failing": False, "rows": [], "findings": [], "memory": {}})
        web = start_web(self.ctl, SimpleNamespace(lock=threading.Lock(), records={}), root / "guard", root,
                        SimpleNamespace(pending={}, failed=False, countdown=lambda: None), inventory, reader,
                        SimpleNamespace(changes=lambda: [], writable=lambda: ["island"]))
        self.assertIsNotNone(web, self.said)
        self.addCleanup(web.close)
        login = "Basic " + base64.b64encode(b"admin:" + b"ab" * 32).decode()
        pages = {}
        for path in ("/", "/api/state", "/api/status", "/api/history", "/api/settings", "/api/settings?refresh=1", "/api/profiles", "/api/players", "/api/players?refresh=1", "/api/mods", "/api/backups"):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request("GET", path, headers={"Host": f"127.0.0.1:{port}", "Authorization": login})
            response = connection.getresponse()
            pages[path] = response.read()
            self.assertEqual(response.status, 200, path)
            connection.close()
        self.assertEqual(json.loads(pages["/api/settings"])["maps"], ["island"])
        self.assertEqual(json.loads(pages["/api/settings"])["writable"], ["island"])
        web.scheduler.countdown = lambda: {"action": "stop", "maps": ["island"], "seconds": 9}
        cancelled = []
        web.scheduler.cancel_manual = lambda: cancelled.append(1) or True
        origin = {"Host": f"127.0.0.1:{port}", "Authorization": login, "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"}
        for body, token, status in (("{}", "wrong", 403), ('{"id": 1}', web.csrf, 404), ("{}", web.csrf, 200)):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request("POST", "/api/countdown/cancel", body=body, headers={**origin, "X-CSRF-Token": token})
            self.assertEqual(connection.getresponse().status, status)
            connection.close()
        self.assertEqual(cancelled, [1])
        self.assertNotIn("failed internally", "\n".join(self.said))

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
        self.assertEqual(request("GET", "/api/status", {"Host": "localhost"})[0], 401)
        self.assertEqual(request("GET", "/app.js", {"Host": "localhost"})[0], 401)
        self.assertEqual(request("GET", "/api/history", {"Host": "localhost"})[0], 401)
        self.assertEqual(request("GET", "/api/settings", {"Host": "localhost"})[0], 401)
        self.assertEqual(request("GET", "/api/settings", auth)[0], 200)
        self.assertEqual(request("GET", "/api/settings?file=/etc/passwd", auth)[0], 404)
        for query in ("", "?before=5&map=island&problems=1"):
            self.assertEqual(request("GET", "/api/history" + query, auth)[0], 200)
        for query in ("?before=0", "?before=1%20OR%201", "?map=../x", "?problems=0", "?x=1", "?map=a&map=b", "?junk"):
            self.assertEqual(request("GET", "/api/history" + query, auth)[0], 400, query)
        login = {"Host": "localhost", "Authorization": "Basic test"}
        for path in ("/", "/style.css", "/app.js"):
            self.assertEqual(request("GET", path, login)[0], 200, path)
        for path in ("/index.html", "/web/app.js", "/../controller.json", "/%2e%2e/api.key", "/api.key", "/app/ark_web.py", "/app.js?x"):
            self.assertEqual(request("GET", path, login)[0], 404, path)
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


if __name__ == "__main__":
    unittest.main()
