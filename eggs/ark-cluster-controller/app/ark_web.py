# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in, private web console for the existing ARK controller.

No direct power/RCON client, arbitrary command endpoint, or secret exposure.
Run behind a trusted HTTPS reverse proxy for non-loopback deployments.
"""
import base64
import collections
import datetime as dt
import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import pathlib
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse

from ark_access import OPERATE, OWNER, Access, Person, acting, actor
from ark_integrations import CONTROLLER_VERSION, backup_settings, discord_settings
from ark_inventory import discovery_enabled
from ark_maintenance import MODES, announcement_text, next_allowed, player_settings, schedule_settings
from ark_paths import locate
from ark_save_verification import verification_settings
from ark_backups import switch
from ark_game import game_check_enabled
from ark_mods import mod_check_enabled
from ark_recovery import restart_mode
from ark_settings import SECRET
from ark_settings_edit import SAFE_NAME, reference
from ark_updates import update_check_enabled

# Read once at start. Requests only select an entry here and never open a file.
ASSETS = {route: ((pathlib.Path(__file__).with_name("web") / name).read_text(encoding="utf-8"), kind + "; charset=utf-8")
          for route, name, kind in (("/", "index.html", "text/html"), ("/style.css", "style.css", "text/css"),
                                    ("/app.js", "app.js", "application/javascript"))}

CONFIRMED = ("stop", "restart")  # actions that take maps offline
STOP_UNPROTECTED = "Stop and restart unavailable: player awareness is disabled (players.enabled). Use the controller console instead"


def listener(raw, default_port):
    """Address, port and permitted clients; only private addresses, because a proxy does HTTPS."""
    bind = ipaddress.IPv4Address(raw.get("bind", "127.0.0.1"))
    port = raw.get("port", default_port)
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid web listener port")
    clients = raw.get("allowed_clients", ["127.0.0.1"])
    private = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
    if not isinstance(clients, list) or not clients or len(clients) > 32:
        raise ValueError("Configure exact trusted client IPv4 addresses")
    clients = {ipaddress.IPv4Address(x) for x in clients}
    if any(not any(x in net for net in private) for x in clients):
        raise ValueError("Only private client addresses are permitted")
    if not bind.is_unspecified and not any(bind in net for net in private):
        raise ValueError("Only a private listener is permitted")
    return bind, port, clients


def load_settings(root):
    path = locate(root, "webui.json")
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    allowed = {"enabled", "bind", "port", "origin", "allowed_clients"}
    if not isinstance(raw, dict) or set(raw) - allowed or type(raw.get("enabled", False)) is not bool:
        raise ValueError("Invalid config/webui.json")
    if not raw.get("enabled", False):
        return None
    bind, port, clients = listener(raw, 65004)
    origin = raw.get("origin", f"http://127.0.0.1:{port}")
    url = urllib.parse.urlsplit(origin)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment or not re.fullmatch(r"[A-Za-z0-9.:-]+", url.netloc)
            or origin != f"{url.scheme}://{url.netloc}" or url.port == 0):
        raise ValueError("Configure one exact origin (scheme, host and optional port)")
    if url.scheme == "http" and (not bind.is_loopback or url.hostname != "127.0.0.1" or url.port != port
                                  or any(not x.is_loopback for x in clients)):
        raise ValueError("Non-loopback web access requires an HTTPS reverse proxy")
    key = locate(root, "webui.key")
    if key.is_symlink() or not key.is_file():
        raise ValueError("Create a private secrets/webui.key with a random password")
    if key.stat().st_mode & 0o077 and os.name != "nt":
        raise ValueError("secrets/webui.key must have mode 600 or 400")
    password = key.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", password):
        raise ValueError("secrets/webui.key must contain exactly 64 characters 0-9 and a-f; delete the file and restart the controller to create a valid one")
    return {"bind": str(bind), "port": port, "origin": origin, "host": url.netloc,
            "clients": clients, "users": locate(root, "webui-users.key"), "authorization": "Basic " + base64.b64encode(("admin:" + password).encode()).decode()}


class RejectionLog:
    """Bounded audit lines: fixed reasons and the peer address, never request contents."""
    LINES, WINDOW = 5, 60

    def __init__(self, say, *, clock=time.monotonic, record=lambda reason, repeated: None):
        self.say, self.clock, self.record = say, clock, record
        self.lock = threading.Lock()
        self.windows = {}

    def __call__(self, reason, address):
        with self.lock:
            now = self.clock()
            started, count = self.windows.get(reason, (now, 0))
            suppressed = 0
            if now - started >= self.WINDOW:
                suppressed, started, count = max(0, count - self.LINES), now, 0
            self.windows[reason] = (started, count + 1)
        if count < self.LINES:
            extra = f" ({suppressed} similar rejections suppressed earlier)" if suppressed else ""
            self.say(f"Web request rejected: {reason}; client {address}{extra}")
            self.record(reason, False)
        elif count == self.LINES:
            self.say(f"Web request rejected: {reason}; further lines suppressed for up to {self.WINDOW}s")
            self.record(reason, True)


MAX_CONNECTIONS = 16
REQUEST_SECONDS = 15


class BoundedServer(http.server.ThreadingHTTPServer):
    """Reject strangers before allocating a thread; bound connections and total time."""
    daemon_threads = True

    def __init__(self, address, handler, *, clients, say, rejected=lambda *_: None, limit=MAX_CONNECTIONS, seconds=REQUEST_SECONDS, clock=time.monotonic):
        self.clients, self.say, self.seconds, self.clock = clients, say, seconds, clock
        self.rejected = rejected
        self.slots = threading.BoundedSemaphore(limit)
        self.deadlines = {}
        self.deadline_lock = threading.Lock()
        super().__init__(address, handler)

    def verify_request(self, request, client_address):
        if ipaddress.ip_address(client_address[0]) in self.clients:
            return True
        self.rejected("address not in allowed_clients", client_address[0])
        return False

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.rejected("connection limit reached", client_address[0])
            self.shutdown_request(request)
            return
        with self.deadline_lock:
            self.deadlines[request] = self.clock() + self.seconds
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.release(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.release(request)

    def release(self, request):
        with self.deadline_lock:
            known = self.deadlines.pop(request, None) is not None
        if known:
            self.slots.release()

    def service_actions(self):
        # Runs in the accept loop. Socket timeouts restart on every byte; this
        # deadline does not. Shutdown makes the handler thread see end-of-file.
        with self.deadline_lock:
            expired = [request for request, deadline in self.deadlines.items() if self.clock() >= deadline]
        for request in expired:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (OSError, ValueError)):
            self.say(f"Web request failed internally: {type(error).__name__}")


SETTING_TEXTS = {
    "setting_queued": ("Game setting will change", "info"),
    "setting_applied": ("Game setting changed", "success"),
    "setting_failed": ("Game setting not changed", "error"),
    "setting_uncertain": ("Map not started: settings file not confirmed; see the console", "error"),
}


def event_text(payload):
    """Render only fixed event text; never forward raw logs or arbitrary fields."""
    kind = payload.get("kind")
    action = payload.get("action")
    if kind in ("operation_completed", "operation_failed"):
        if action not in ("start", "stop", "save", "restart", "backup"):
            return None
        label = f"forced {action}" if payload.get("mode") == "forced" else action
        return (f"{label.capitalize()} {'request completed' if kind == 'operation_completed' else 'failed or refused'}",
                "success" if kind == "operation_completed" else "error")
    if kind == "mode_changed":
        return f"Mode for schedules: {payload.get('mode') if payload.get('mode') in MODES else 'changed'}", "info"
    if kind in SETTING_TEXTS:
        name = str(payload.get("setting", ""))
        return SETTING_TEXTS[kind][0] + (f": {name}" if (SAFE_NAME.fullmatch(name) or re.fullmatch(r"\d{1,4} settings", name)) and not SECRET.search(name) else ""), SETTING_TEXTS[kind][1]
    if kind == "maintenance_blocked":
        cause = {"players present": "players are online", "player count unknown": "the number of players is unknown"}.get(
            payload.get("reason"), "players present or player state unknown")
        return f"Stop blocked: {cause}", "warning"
    messages = {
        "save_rcon_confirmed": ("World Saved acknowledged", "info"),
        "save_file_updated": ("Save file updated; checking stability", "info"),
        "save_verified": ("Save verified", "success"),
        "save_verification_failed": ("Save verification failed", "error"),
        "save_verification_timeout": ("Save verification timed out", "error"),
        "maintenance_warning": ("Maintenance warning sent", "warning"),
        "backup_completed": ("Backup verified", "success"),
        "backup_failed": ("Backup failed or unconfirmed", "error"),
        "backup_check_failed": ("Backup is not usable", "error"),
        "restore_started": ("Restoring a world started", "warning"),
        "restore_completed": ("World restored; the map stays offline", "success"),
        "restore_failed": ("Restore failed; see the console before starting the map", "error"),
        "health_alert": ("Health alert", "warning"),
        "health_recovered": ("Health recovered", "success"),
        "shutdown_failed": ("Shutdown incomplete", "error"),
        "operation_interrupted": ("Controller stopped during an action; not repeated", "error"),
        "map_discovered": ("New ARK server found in the panel; see Status", "info"),
        "game_update_available": ("A new version of the ARK server is available; restart these maps to use it", "info"),
        "game_updated": ("The ARK server of this map was updated", "success"),
        "mods_changed": ("Mod list of this map changed; used after the next start", "success"),
        "mods_partly_changed": ("Mods differ between maps: some maps did not get the new list. Do not travel between them yet", "error"),
        "mods_change_failed": ("Mod list of this map not changed; see the console", "error"),
        "mod_updated": ("A mod was updated on Steam; restart these maps to use it", "info"),
        "join_hint_sent": ("Player told about a survivor on another map", "info"),
        "player_list_written": ("Player list updated", "success"),
        "player_list_failed": ("Player list not updated; see the console", "error"),
        "player_list_conflict": ("Player list was changed outside the controller; see Players", "warning"),
        "map_asleep": ("Nobody played, so this map went to sleep; start it to play", "info"),
        "backup_copied": ("Backup copied outside the node", "success"),
        "backup_copy_failed": ("Backup not copied outside the node", "error"),
        "map_crashed": ("Map went down without being stopped", "error"),
        "map_crash_restarted": ("Map crashed and was started again by the panel", "warning"),
        "map_stopped_outside": ("Map was stopped outside this controller", "info"),
        "map_started_outside": ("Map was started outside this controller", "info"),
        "map_restart_stopped": ("Map is not started automatically; it needs your attention", "error"),
        "map_missing": ("Map is no longer visible in the panel", "warning"),
        "map_found": ("Map is visible in the panel again", "success"),
        "cluster_problem": ("Problem between maps found; see Status", "error"),
        "cluster_recovered": ("Problem between maps solved", "success"),
        "users_changed": ("Dashboard users changed", "info"),
        "web_denied": ("Dashboard access refused", "warning"),
        "restart_failed": ("Restart unfinished; maps may still be offline", "error"),
        "maintenance_countdown": ("Countdown started; players are warned", "warning"),
        "maintenance_cancelled": ("Countdown cancelled", "warning"),
        "maintenance_failed": ("Action after a countdown failed or was refused", "error"),
        "maintenance_completed": ("Action after a countdown completed", "success"),
        "day_set": ("It is morning on this map; rain and fog were asked to stop", "success"),
        "day_failed": ("Time not changed; see the console", "error"),
        "announcement_sent": ("Message to players accepted", "success"),
        "announcement_failed": ("Message to players not confirmed", "error"),
        "update_available": ("A newer controller version is available", "info"),
        "update_prepared": ("Controller update prepared; actions blocked", "warning"),
        "update_cancelled": ("Controller update cancelled", "info"),
        "update_expired": ("Controller update preparation expired", "warning"),
        "map_start_blocked": ("Map not started: the last restore did not finish; see Backups", "warning"),
        "restore_accepted": ("World accepted after an unfinished restore; the map can start", "warning"),
        "schedule_claimed": ("Scheduled action due", "info"),
        "schedule_deferred": ("Scheduled action waiting: players present or unknown", "warning"),
        "schedule_countdown": ("Scheduled maintenance countdown started", "warning"),
        "schedule_skipped": ("Scheduled action skipped", "warning"),
        "schedule_failed": ("Scheduled action failed or refused", "error"),
        "schedule_completed": ("Scheduled action completed", "success"),
    }
    return messages.get(kind)


# Shown on the History page only; too frequent or too technical for the live feed.
HISTORY_TEXTS = {
    "controller_started": ("Controller started", "info"),
    "controller_stopped": ("Controller stopped", "info"),
    "config_changed": ("Configuration changed or reloaded", "info"),
    "health_state_changed": ("Map state changed", "info"),
    "health_alert_suppressed": ("Health alert closed: map stopped or disabled", "info"),
}
SOURCES = ("console", "web", "scheduler", "autostart", "recovery", "sleep", "discord", "shutdown")
HISTORY_PAGE = 50
DELAYS = (60, 300, 600, 900, 1800, 3600)  # seconds of warning offered in the stop dialog


class WebConsole:
    def __init__(self, ctl, monitor, guard, settings, *, clock=time.monotonic):
        self.ctl, self.monitor, self.guard, self.settings = ctl, monitor, guard, settings
        self.clock = clock
        self.lock = threading.Lock()
        self.events = collections.deque(maxlen=150)
        self.job = None
        self.challenge = None
        self.csrf = secrets.token_urlsafe(32)
        self.access = Access(settings.get("users"), lambda: self.settings.get("authorization"), ctl.say)
        self.closing = False
        self.cached_maps = []
        self.scheduler = self.inventory = self.settings_reader = self.editor = self.recovery = self.profiles = self.whitelist = self.activity = self.mods = self.mod_list = self.game = self.sleep = self.bot = self.schedules = self.store = self.restore_plan = self.mod_plan = self.plan = None
        self.started = dt.datetime.now(dt.timezone.utc)
        self.cached_flags = {"stop_protected": False, "health_enabled": False}
        self.httpd = None
        self.rejected = RejectionLog(ctl.say, record=self.denied)
        for item in reversed(ctl.journal.events(100)):  # continue the feed of before a restart
            self.publish({**item, "at": self.iso(item["at"])})

    @staticmethod
    def iso(value):
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()

    def denied(self, reason, repeated):
        """Record refused access. Only repeated attempts become a notification."""
        event = {"kind": "web_denied", "reason": reason, **({"user": actor()} if actor() else {})}
        if repeated:
            self.ctl.emit("web_denied", reason=f"repeated: {reason}")
        else:
            self.ctl.journal.event(event, "warning")
            self.publish(event)

    def token_for(self, person):
        """A CSRF token belongs to one person."""
        return self.csrf if person.name == OWNER else hmac.new(self.csrf.encode(), person.name.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def spawn(work, name=None):
        """A thread that still knows for whom it works."""
        who = actor()

        def run():
            with acting(who):
                work()
        threading.Thread(target=run, name=name, daemon=True).start()

    def user_post(self, path, data):
        """Answer for /api/users/..., or None for an unknown request. Only administrators get here."""
        keys, known = set(data), self.ctl.servers
        actions = {"add": ({"name", "role", "maps"}, lambda: {"password": self.access.add(data["name"], data["role"], data["maps"], known)}),
                   "change": ({"name", "role", "maps"}, lambda: self.access.update(data["name"], data["role"], data["maps"], known)),
                   "reset": ({"name"}, lambda: {"password": self.access.reset(data["name"])}),
                   "remove": ({"name"}, lambda: self.access.remove(data["name"]))}
        fields, run = actions.get(path.removeprefix("/api/users/"), (None, None))
        if fields != keys:
            return None
        answer = run() or {"accepted": True}
        self.ctl.say(f"Dashboard user {data['name']}: {path.rpartition('/')[2]} by {actor()}.")
        self.ctl.emit("users_changed")
        return answer

    def limited(self, page, person):
        """The state without maps that this person may not see."""
        page.update(csrf=self.token_for(person), me={"name": person.name, "role": person.role, "everywhere": person.everywhere})
        if person.everywhere:
            return page
        for key in ("active", "countdown"):
            if page[key] and not person.sees(page[key]["maps"]):
                page[key] = None
        if page["next"] and not person.sees([page["next"]["target"]]):
            page["next"] = None
        if page["job"] and not person.sees([page["job"]["target"]]):
            page["job"] = None
        page["maps"] = [row for row in page["maps"] if person.sees([row["alias"]])]
        page["events"] = [event for event in page["events"] if person.sees(event["targets"])]
        return page

    def permitted(self, person, path, data):
        """Limits of an operator within the requests that the role allows."""
        if person.admin:
            return True
        if path == "/api/countdown/cancel":
            countdown = self.scheduler.countdown() if self.scheduler else None
            return not countdown or person.sees(countdown["maps"])
        target = data.get("target")
        if path in ("/api/prepare", "/api/action") and data.get("action") not in OPERATE:
            return False
        # A countdown goes on with players online, so it is a form of force.
        return not data.get("force") and not data.get("delay") and (person.everywhere or isinstance(target, str) and person.sees([target]))

    def history(self, query, person=Person(OWNER, "admin", "all")):
        """One page of stored events as fixed texts; the console shows more detail."""
        options = urllib.parse.parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3) if query else {}
        if set(options) - {"before", "map", "problems"} or any(len(value) != 1 for value in options.values()):
            raise ValueError("Invalid request")
        before, name = options.get("before", [None])[0], options.get("map", [None])[0]
        if before is not None and not re.fullmatch(r"[1-9][0-9]{0,15}", before):
            raise ValueError("Invalid request")
        if name is not None and not re.fullmatch(r"[a-z0-9_-]{1,64}", name) or options.get("problems", ["1"]) != ["1"]:
            raise ValueError("Invalid request")
        rows, last = [], int(before) if before else None
        for _ in range(10):  # a person with few maps can have long gaps
            items = self.ctl.journal.events(HISTORY_PAGE + 1, before=last, name=name, problems="problems" in options)
            for item in items[:HISTORY_PAGE]:
                text = event_text(item) or HISTORY_TEXTS.get(item["kind"])
                if item["kind"] == "health_state_changed":
                    old, new = (x if re.fullmatch(r"[a-z-]{1,30}", x) else "unknown" for x in (item.get("previous", "unknown"), item.get("status", "unknown")))
                    text = (f"Map state: {old} → {new}", "info")
                if text and person.sees(item["maps"]):
                    rows.append({"at": self.iso(item["at"]), "message": text[0], "level": text[1], "targets": item["maps"],
                                 "source": item.get("source") if item.get("source") in SOURCES else None, "user": item.get("user")})
            last = items[HISTORY_PAGE - 1]["id"] if len(items) > HISTORY_PAGE else None
            if last is None or person.everywhere or len(rows) >= HISTORY_PAGE // 2:
                break
        return {"events": rows, "before": last}

    def note(self, message, level="info", targets=(), at=None):
        with self.lock:
            self.events.append({"at": at or dt.datetime.now(dt.timezone.utc).isoformat(), "message": message,
                                "level": level, "targets": list(targets)})

    def publish(self, event):
        rendered = event_text(event)
        if rendered is None:
            return
        targets = event.get("maps", [event.get("map")])
        if not isinstance(targets, (list, tuple)):
            targets = []
        targets = [x for x in targets if isinstance(x, str) and re.fullmatch(r"[a-z0-9_-]{1,64}", x)]
        self.note(*rendered, targets=targets, at=event.get("at"))

    def snapshot(self):
        available = self.ctl.lock.acquire(blocking=False)
        live = False
        try:
            if available:
                live = self.ctl.enabled and not self.ctl.reserved()
                config = self.ctl.config
                with self.monitor.lock:
                    records = dict(self.monitor.records)
                with self.ctl.save_verifier.lock:
                    saves = dict(self.ctl.save_verifier.records)
                rows = []
                health = config.get("health", {})
                memory = self.inventory.view()["memory"] if self.inventory else {}
                _, intents = self.ctl.intent_snapshot()
                for alias, spec in self.ctl.servers.items():
                    rec = records.get(alias, {})
                    save = saves.get(alias, {})
                    fresh = (health.get("enabled", False) and rec.get("spec") == spec
                             and rec.get("intent") == intents.get(spec["id"])
                             and all(rec.get("settings", {}).get(k) == v for k, v in health.items())
                             and self.ctl.clock() - rec.get("sample_time", -1e20) <= health.get("stale_after_seconds", 180))
                    verified = save.get("verified_at") if save.get("spec") == spec else None
                    active = fresh and rec.get("panel_state") in ("running", "starting")
                    metrics = rec.get("metrics", {}) if active else {}
                    limit = memory.get(alias)
                    rows.append({"alias": alias, "enabled": spec.get("enabled", True),
                                 "cpu": round(metrics["cpu_absolute"]) if metrics.get("cpu_absolute") is not None else None,
                                 "memory": round(metrics["memory_bytes"] / 1048576) if metrics.get("memory_bytes") is not None else None,
                                 "memory_limit": limit,
                                 "uptime": round(metrics["uptime"] / 60000) if metrics.get("uptime") is not None else None,
                                 "players": rec.get("players") if active else None,
                                 "players_at": rec.get("players_at") if active else None,
                                 "update": bool(self.game and active and self.game.waiting(alias)),
                                 "asleep": bool(self.sleep and not active and self.ctl.asleep(alias)),
                                 "note": self.recovery.note(alias) if self.recovery and fresh else None,
                                 "expected": rec.get("expected") if fresh and rec.get("alarm") else None,
                                 "state": rec.get("panel_state", "unknown") if fresh else "unknown",
                                 "health": rec.get("status", "unknown") if fresh else "unknown",
                                 "last_save": dt.datetime.fromtimestamp(verified, dt.timezone.utc).isoformat() if verified is not None else None})
                self.cached_maps = rows
                self.cached_flags = {"stop_protected": self.stop_protected(),
                                     "health_enabled": bool(health.get("enabled", False))}
        finally:
            if available:
                self.ctl.lock.release()
        running = self.ctl.active
        active = {"action": running["action"], "maps": running["maps"], "started": self.iso(running["started"])} if running else None
        with self.lock:
            busy = not available or bool(self.job and self.job["state"] == "running")
            return {"maps": list(self.cached_maps), **self.cached_flags, "live": bool(live), "busy": busy or self.closing,
                    "active": active, "blocked": self.blocked(), "countdown": self.scheduler.countdown() if self.scheduler else None, "next": self.upcoming(),
                    "job": dict(self.job) if self.job else None, "events": list(self.events),
                    "version": "v" + CONTROLLER_VERSION, "update": self.ctl.update_available, "csrf": self.csrf}

    def blocked(self):
        """Why actions are unavailable, as a fixed text, or None."""
        if not self.ctl.enabled:
            return "Read-only mode: set enabled to true in config/controller.json and run config reload."
        if self.ctl.update_pending():
            return "A controller update is prepared. Type update cancel in the console to undo this."
        if self.ctl.manual_maintenance_pending:
            return "A countdown is running; other actions are blocked until it ends or is cancelled."
        return None

    def upcoming(self):
        """The first scheduled action, and whether one is waiting for players."""
        try:
            settings = schedule_settings(self.ctl.config)
            if not settings["enabled"] or not self.ctl.enabled or not self.scheduler or self.scheduler.failed:
                return None
            for job in list(self.scheduler.pending.values()):
                return {"action": job["schedule"]["action"], "target": job["schedule"]["target"], "at": None}
            now = dt.datetime.now(dt.timezone.utc)
            due = [(next_allowed(item, now, self.ctl.config), item) for item in settings["schedules"] if item.get("enabled", True)]
            due = [(at, item) for at, item in due if at]
            if not due:
                return None
            at, item = min(due, key=lambda pair: pair[0])
            return {"action": item["action"], "target": item["target"], "at": at.astimezone(dt.timezone.utc).isoformat()}
        except (ValueError, KeyError, RuntimeError):
            return None

    def status_page(self):
        """Read-only overview. Never includes addresses, server IDs or key names."""
        config = self.ctl.config  # replaced as a whole on reload, never edited in place
        players, backup, discord = player_settings(config), backup_settings(config), discord_settings(config)
        health = config.get("health", {}).get("enabled", False)
        maps = [spec for spec in config["servers"].values() if spec.get("enabled", True)]
        verified = sum(verification_settings(spec)["enabled"] for spec in maps)
        restarts = sum(restart_mode(spec) == "on" for spec in maps)
        scheduler = self.scheduler
        pending = dict(scheduler.pending) if scheduler else {}

        def row(label, value, level="info"):
            return {"label": label, "value": value, "level": level}

        if self.ctl.update_pending():
            work = row("Maintenance", "Controller update prepared; actions blocked", "warning")
        elif self.ctl.manual_maintenance_pending:
            work = row("Maintenance", "Countdown running", "warning")
        elif pending:
            work = row("Maintenance", "Scheduled maintenance waiting", "warning")
        else:
            work = row("Maintenance", "Nothing pending")
        groups = [
            {"title": "Controller", "rows": [
                row("Version", "v" + CONTROLLER_VERSION),
                row("Update", f"{self.ctl.update_available} available", "warning") if self.ctl.update_available else
                row("Update", "No newer version known" if update_check_enabled(config) else "Automatic check is off"),
                row("Mode", "Live", "success") if self.ctl.enabled else row("Mode", "Read-only: no actions possible", "warning"),
                work,
                row("Maps", f"{len(maps)} enabled of {len(config['servers'])}")]},
            {"title": "Protection", "rows": [
                row("Player check before stop", "On", "success") if players["enabled"] else
                row("Player check before stop", "Off: Stop is unavailable here", "warning"),
                row("Health monitoring", "On", "success") if health else
                row("Health monitoring", "Off: map buttons are unavailable here", "warning"),
                row("Start again after a crash", f"{restarts} of {len(maps)} maps" if restarts else "Off", "success" if restarts else "info"),
                row("Save file verification", f"{verified} of {len(maps)} maps", "success" if maps and verified == len(maps) else "info"),
                row("Start maps with controller", "On" if config.get("autostart", True) else "Off"),
                row("Operation journal", "Unavailable: see the console", "warning") if self.ctl.journal.failed else
                row("Operation journal", "On", "success")]},
            {"title": "Services", "rows": [
                row("Discord notifications", f"On, {len(discord['destinations'])} destination(s)", "success") if discord["enabled"] else
                row("Discord notifications", "Off"),
                row("Backups", f"On, {backup['policy']}", "success") if backup["enabled"] else row("Backups", "Off")]}]

        if self.inventory:
            groups.append({"title": "Cluster", "rows": self.cluster_rows(row, config)})
        if scheduler and scheduler.failed:
            groups[2]["rows"].append(row("Scheduler", "Stopped after an error; see the console", "error"))
        return {"groups": groups, "started": self.started.isoformat()}

    def game_settings(self, *, refresh=False):
        """Settings per map. Passwords were already removed while reading."""
        if not self.settings_reader:
            return {"at": None, "maps": [], "errors": {}, "rows": [], "warnings": {}, "missing": {}, "unread": []}
        result = self.settings_reader.read(refresh=refresh)
        changes = [{**item, "created": self.iso(item["created"]), "finished": self.iso(item["finished"]) if item["finished"] else None}
                   for item in (self.editor.changes() if self.editor else [])]
        return {**result, "at": self.iso(result["at"]), "changes": changes, "writable": self.editor.writable() if self.editor else [],
                "rows": [{**row, "ref": ref, "kind": kind, "editable": ref is not None}
                         for row in result["rows"] for ref, kind in [reference(row)]]}

    def changeable(self, *, files=True):
        if files and not self.editor or not self.ctl.enabled or self.ctl.reserved():
            raise ValueError("Controller is read-only or maintenance or an update is pending")

    def servers_of(self, names):
        """Who confirms which servers: a preview is not valid for anything else."""
        return actor(), {name: self.ctl.servers.get(name, {}).get("id") for name in names}

    def keep_plan(self, items):
        """The returned token stands for exactly these changes."""
        token = secrets.token_urlsafe(24) if items else None
        with self.lock:
            self.plan = (token, items, self.clock() + 300, self.servers_of(name for name, _ in items)) if items else None
        return token

    def plan_setting(self, name, value, maps):
        self.changeable()
        plan = self.editor.preview(name, value, maps)
        return {**plan, "token": self.keep_plan([(row["map"], {plan["name"]: plan["value"]}) for row in plan["maps"] if not row["error"]])}

    def plan_profile(self, name, maps):
        self.changeable()
        rows = self.editor.preview_many(self.profiles.values(name), maps)
        return {"maps": rows, "token": self.keep_plan(self.editor.ready(rows))}

    def plan_undo(self, ids):
        self.changeable()
        alias, values = self.editor.undo_values(ids)
        rows = self.editor.preview_many(values, [alias])
        return {"maps": rows, "token": self.keep_plan(self.editor.ready(rows))}

    def save_setting(self, token):
        with self.lock:
            plan, self.plan = self.plan, None
        if not plan or not isinstance(token, str) or not hmac.compare_digest(token, plan[0]) or self.clock() >= plan[2] or plan[3] != self.servers_of(name for name, _ in plan[1]):
            raise ValueError("The preview expired; look at the change again")
        self.editor.queue_many(plan[1], "web")
        return {"accepted": True}

    def profile_list(self):
        if not self.profiles:
            return {"profiles": [], "error": None}
        try:
            return {"profiles": self.profiles.view(), "error": None}
        except ValueError as exc:
            return {"profiles": [], "error": str(exc)}

    def profile_post(self, path, data):
        """Answer for /api/profiles/..., or None for an unknown request."""
        if not self.profiles:
            return None
        if path == "/api/profiles/choices" and set(data) == {"map"}:
            return {"settings": self.profiles.candidates(data["map"])}
        if path == "/api/profiles/save" and set(data) == {"name", "map", "settings"} and isinstance(data["settings"], list):
            return {"count": self.profiles.save(data["name"], data["map"], data["settings"])}
        if path == "/api/profiles/delete" and set(data) == {"name"}:
            self.profiles.delete(data["name"])
            return {"accepted": True}
        if path == "/api/profiles/preview" and set(data) == {"name", "maps"}:
            return self.plan_profile(data["name"], data["maps"])
        return None

    def store_change(self, edit):
        try:
            self.store.change(edit)
        except (RuntimeError, OSError) as exc:
            raise ValueError(str(exc) if type(exc) is RuntimeError else "The configuration could not be stored") from None

    def mod_page(self, *, refresh=False):
        if not self.mods:
            return {"rows": [], "maps": [], "unread": [], "error": None, "watch": False}
        game = None
        try:
            if self.game:
                game, view = self.game.check(refresh=refresh)
                game = {**game, "newest": game["newest"] and self.iso(game["newest"]["at"]), "watch": game_check_enabled(self.ctl.config),
                        "rows": [{**row, "updated": row["updated"] and self.iso(row["updated"])} for row in game["rows"]]}
            else:
                view = self.mods.view(refresh=refresh)
            plan = self.mod_list.view(view["lists"]) if self.mod_list else None
            if plan:
                plan["maps"] = [{**row, "changed": row["changed"] and self.iso(row["changed"])} for row in plan["maps"]]
        except Exception as exc:
            return {"rows": [], "maps": [], "unread": [], "watch": False, "error": f"The mods could not be read ({type(exc).__name__}); try again"}
        view.pop("lists")
        return {**view, "rows": [{**row, "updated": row["updated"] and self.iso(row["updated"])} for row in view["rows"]], "watch": mod_check_enabled(self.ctl.config), "game": game, "list": plan}

    def mod_post(self, path, data):
        """Answer for /api/mods/..., or None for an unknown request."""
        keys = set(data)
        if path == "/api/mods/watch" and keys == {"what", "on"} and data["what"] in ("mod_check", "game_check") and type(data["on"]) is bool and self.store:
            self.changeable(files=False)
            self.store_change(lambda config: config.update({data["what"]: data["on"]}))
            return {"accepted": True}
        if not self.mod_list:
            return None
        if path == "/api/mods/find" and keys == {"text"}:
            return self.mod_list.find(data["text"])
        if path == "/api/mods/preview" and keys == {"list"} or path == "/api/mods/undo" and keys == {"map"} and isinstance(data["map"], str):
            self.changeable(files=False)
            entries = data["list"] if "list" in data else self.mod_list.undo(data["map"])
            plan = self.mod_list.preview(entries)
            if "map" in data:
                plan["maps"] = [row for row in plan["maps"] if row["map"] == data["map"]]
            token = secrets.token_urlsafe(24)
            with self.lock:
                self.mod_plan = (token, entries, plan["maps"], self.clock() + 300, self.servers_of(row["map"] for row in plan["maps"]))
            return {**plan, "token": token}
        if path == "/api/mods/save" and keys == {"token"}:
            return self.save_mods(data["token"])
        return None

    def save_mods(self, token):
        self.changeable(files=False)
        with self.lock:
            if self.closing or self.job and self.job["state"] == "running":
                raise ValueError("Controller busy; try again")
            plan, self.mod_plan = self.mod_plan, None
            if not plan or not isinstance(token, str) or not hmac.compare_digest(token, plan[0]) or self.clock() >= plan[3] or plan[4] != self.servers_of(row["map"] for row in plan[2]):
                raise ValueError("The preview expired; look at the change again")
            self.job = {"id": secrets.token_hex(8), "action": "mods", "target": "all", "state": "running"}
            ident = self.job["id"]

        def work():
            ok = False
            try:
                ok = self.mod_list.apply(plan[1], plan[2])
            except (ValueError, RuntimeError) as exc:
                self.note(f"Mods not changed: {exc}", "error")
            except Exception:
                self.note("Mods not changed; see the console", "error")
            finally:
                with self.lock:
                    if self.job and self.job["id"] == ident:
                        self.job["state"] = "completed" if ok else "failed"
        self.spawn(work, "ark-mod-list")
        return {"accepted": True}

    def schedule_page(self):
        if not self.schedules:
            return {"rows": [], "waiting": [], "error": "Not available"}
        view = self.schedules.view()
        for row in view["rows"]:
            row["next"] = row["next"] and self.iso(row["next"])
            row["last"] = row["last"] and {**row["last"], "at": self.iso(row["last"]["at"])}
        for item in view["waiting"]:
            item["until"] = self.iso(item["until"])
        view["sleep"] = self.sleep.view() if self.sleep else []
        view["mode"]["until"] = view["mode"]["until"] and self.iso(view["mode"]["until"])
        return view

    def schedule_post(self, path, data):
        """Answer for /api/schedules/..., or None for an unknown request."""
        actions = {"save": (("name", "action", "target", "time", "days", "timezone", "online"),
                            lambda: self.schedules.save(data["name"], data["action"], data["target"], data["time"], data["days"], data["timezone"], data["online"])),
                   "hours": (("target", "opens", "closes", "days", "timezone", "online"),
                             lambda: self.schedules.hours(data["target"], data["opens"], data["closes"], data["days"], data["timezone"], data["online"])),
                   "toggle": (("name", "on"), lambda: self.schedules.toggle(data["name"], data["on"])),
                   "remove": (("name",), lambda: self.schedules.remove(data["name"])),
                   "switch": (("on",), lambda: self.schedules.switch(data["on"])),
                   "skip": (("name",), lambda: self.scheduler.skip(data["name"])),
                   "sleep": (("map", "minutes"), lambda: self.sleep.set(data["map"], data["minutes"])),
                   "mode": (("name", "days"), lambda: self.schedules.mode(data["name"], data["days"]))}
        fields, run = actions.get(path.removeprefix("/api/schedules/"), (None, None))
        if not self.schedules or fields is None or path.endswith("/sleep") and not self.sleep or set(data) != set(fields) or type(data.get("on", True)) is not bool:
            return None
        if not path.endswith("/skip"):
            self.changeable(files=False)
        try:
            run()
        except (RuntimeError, OSError) as exc:
            raise ValueError(str(exc) if type(exc) is RuntimeError else "The configuration could not be stored") from None
        return {"accepted": True}

    def bot_post(self, path, data):
        """Answer for /api/discord/..., or None for an unknown request."""
        actions = {"turn": ({"on"}, lambda: self.bot.turn(data["on"])),
                   "server": ({"guild"}, lambda: self.bot.choose(data["guild"])),
                   "role": ({"action", "role", "maps"}, lambda: self.bot.allow(data["action"], data["role"], data["maps"]))}
        fields, run = actions.get(path.removeprefix("/api/discord/"), (None, None))
        if not self.bot or fields is None or set(data) != fields:
            return None
        self.changeable(files=False)
        try:
            run()
        except (RuntimeError, OSError) as exc:
            raise ValueError(str(exc) if type(exc) is RuntimeError else "The configuration could not be stored") from None
        self.ctl.say(f"Discord bot: settings changed by {actor()}.")
        return {"accepted": True}

    def backup_page(self):
        settings = backup_settings(self.ctl.config)
        if not settings["enabled"] or settings["method"] != "panel":
            return {"on": False, "bridge": settings["enabled"], "maps": []}
        view = self.ctl.backup.view()
        for entry in view["maps"]:
            entry["rows"] = [{**row, "created": self.iso(row["created"]), "check": row["check"] and {**row["check"], "at": self.iso(row["check"]["at"])}}
                             for row in entry["rows"]]
        offsite = self.ctl.backup.offsite.view() if self.ctl.backup.offsite else None
        for entry in offsite["maps"] if offsite else []:
            entry["rows"] = [{**row, "created": self.iso(row["created"])} for row in entry["rows"]]
        return {"on": True, "policy": settings["policy"], "offsite": offsite, **view}

    def backup_post(self, path, data):
        try:
            return self.backup_action(path, data)
        except (RuntimeError, OSError) as exc:
            text = str(exc)
            raise ValueError("No permission for backups; see check in the console" if "HTTP 403" in text else
                             "The panel did not answer; try again" if text.startswith("API ") or isinstance(exc, OSError) else text) from None

    def backup_action(self, path, data):
        """Answer for /api/backups/..., or None for an unknown request."""
        keys = set(data)
        if path == "/api/backups/enable" and not data and self.store:
            self.changeable(files=False)
            switch(self.store, enable=True)
            return {"accepted": True}
        if path == "/api/backups/retain" and keys == {"retain"} and self.store:
            self.changeable(files=False)
            switch(self.store, retain=data["retain"])
            return {"accepted": True}
        if backup_settings(self.ctl.config)["method"] != "panel":
            return None
        if path == "/api/backups/accept" and keys == {"map"}:
            self.changeable(files=False)
            self.ctl.backup.accept(data["map"])
            return {"accepted": True}
        if path == "/api/backups/lock" and keys == {"map", "uuid"}:
            self.changeable(files=False)
            return {"locked": self.ctl.backup.lock(data["map"], data["uuid"])}
        if path == "/api/backups/check" and keys == {"map", "uuid"}:
            return self.ctl.backup.recheck(data["map"], data["uuid"])
        offsite = self.ctl.backup.offsite
        if path == "/api/backups/copy" and not data and offsite and offsite.settings():
            offsite.command(["now"])
            return {"accepted": True}
        if path == "/api/backups/prepare" and keys == {"map", "uuid", "offsite"} and type(data["offsite"]) is bool and (offsite or not data["offsite"]):
            self.changeable(files=False)
            row = (offsite if data["offsite"] else self.ctl.backup).plan(data["map"], data["uuid"])
            token = secrets.token_urlsafe(24)
            with self.lock:
                self.restore_plan = (token, data["map"], data["uuid"], self.clock() + 120, offsite if data["offsite"] else self.ctl.backup, self.servers_of([data["map"]]))
            return {"token": token, "phrase": "RESTORE", "name": row["name"]}
        if path == "/api/backups/restore" and keys == {"token", "confirmation"}:
            return self.restore_world(data["token"], data["confirmation"])
        return None

    def restore_world(self, token, confirmation):
        self.changeable(files=False)
        with self.lock:
            if self.closing or self.job and self.job["state"] == "running":
                raise ValueError("Controller busy; try again")
            plan, self.restore_plan = self.restore_plan, None  # one attempt, even if invalid
            if (not plan or not isinstance(token, str) or not hmac.compare_digest(token, plan[0]) or confirmation != "RESTORE"
                    or self.clock() >= plan[3] or plan[5] != self.servers_of([plan[1]])):
                raise ValueError("Confirmation expired or invalid; choose the backup again")
            self.job = {"id": secrets.token_hex(8), "action": "restore", "target": plan[1], "state": "running"}
            ident = self.job["id"]

        def work():
            ok = False
            try:
                ok = plan[4].restore(plan[1], plan[2], "web", expected=plan[5][1][plan[1]])
            except ValueError as exc:
                self.note(f"Restore refused: {exc}", "warning", [plan[1]])
            except Exception:
                self.note("Restore failed; see the console before starting the map", "error", [plan[1]])
            finally:
                with self.lock:
                    if self.job and self.job["id"] == ident:
                        self.job["state"] = "completed" if ok else "failed"
        self.spawn(work, "ark-restore")
        return {"accepted": True}

    def player_list(self, *, refresh=False):
        if not self.whitelist:
            return {"players": [], "maps": [], "error": None}
        try:
            seen = None
            if self.activity:
                seen = self.activity.view()
                seen["seen"] = [{**item, "last": self.iso(item["last"])} for item in seen["seen"]]
            return {**self.whitelist.view(refresh=refresh), "activity": seen, "error": None}
        except ValueError as exc:
            return {"players": [], "maps": [], "error": str(exc)}

    def player_post(self, path, data):
        """Answer for /api/players/..., or None for an unknown request."""
        actions = {"/api/players/save": (("id", "name", "note"), lambda: self.whitelist.put(data["id"], data["name"], data["note"])),
                   "/api/players/remove": (("id",), lambda: self.whitelist.remove(data["id"])),
                   "/api/players/sync": (("map", "on"), lambda: self.whitelist.sync(data["map"], data["on"])),
                   "/api/players/resolve": (("map", "mode"), lambda: self.whitelist.resolve(data["map"], data["mode"]))}
        if self.whitelist and path == "/api/players/online" and not data:
            return self.whitelist.online()
        if self.activity and path == "/api/players/survivors" and not data:
            return self.activity.survivors()
        if self.activity and self.store and path == "/api/players/remember" and set(data) == {"track", "hint"} and all(type(x) is bool for x in data.values()):
            self.changeable(files=False)
            self.store_change(lambda config: config.setdefault("players", {}).update(track=data["track"], join_hint=data["track"] and data["hint"]))
            if not data["track"]:
                self.activity.forget()
            return {"accepted": True}
        if not self.whitelist or path not in actions or set(data) != set(actions[path][0]):
            return None
        self.changeable()
        actions[path][1]()
        return {"accepted": True}

    def cancel_setting(self, number):
        if not self.editor:
            raise ValueError("Unknown request")
        self.editor.cancel(number)
        return {"accepted": True}

    def cluster_rows(self, row, config):
        view = self.inventory.view()
        if view["at"] is None:
            if not discovery_enabled(config):
                return [row("Comparison with the panel", "Off")]
            return [row("Comparison with the panel", "Failed; see the console" if view["failing"] else "Not done yet", "warning" if view["failing"] else "info")]
        rows = [row("Comparison with the panel", "Last attempt failed; older result shown", "warning") if view["failing"] else
                row("Comparison with the panel", "Done", "success")]
        rows += [row("New ARK server", item["name"][:60], "warning") for item in view["rows"] if item["state"] == "new"]
        levels = {"FAIL": "error", "WARN": "warning", "OK": "success", "SKIP": "info"}
        rows += [row(", ".join(item["maps"]), item["text"][0].upper() + item["text"][1:], levels[item["level"]]) for item in view["findings"]]
        return rows

    def stop_protected(self):
        """Web stop and restart promise player checks, so they must never run without them."""
        return player_settings(self.ctl.config)["enabled"]

    def roster(self, target):
        if not isinstance(target, str) or (target != "all" and target not in self.ctl.servers):
            raise ValueError("Unknown map")
        names = self.ctl.selected(target)
        if not names:
            raise ValueError("No enabled maps selected")
        return tuple((name, self.ctl.sid(name)) for name in names)

    def prepare(self, action, target):
        """One-time confirmation, bound to the action and the selection."""
        if action not in CONFIRMED:
            raise ValueError("Unsupported action")
        if not self.ctl.lock.acquire(blocking=False):
            raise ValueError("Controller busy; try again")
        try:
            if not self.ctl.enabled or self.ctl.reserved():
                raise ValueError("Controller is read-only or maintenance or an update is pending")
            if not self.stop_protected():
                raise ValueError(STOP_UNPROTECTED)
            roster = self.roster(target)
            # The token is bound to the selection, and the dialog names every map.
            phrase = action.upper() + (" ALL" if target == "all" else "")
            token = secrets.token_urlsafe(24)
            with self.lock:
                if self.closing or self.job and self.job["state"] == "running":
                    raise ValueError("Controller busy; try again")
                self.challenge = (token, (action, target), roster, phrase, self.clock() + 60, actor())
            return {"token": token, "phrase": phrase, "maps": [name for name, _ in roster]}
        finally:
            self.ctl.lock.release()

    def submit(self, action, target, token=None, confirmation=None, *, message=None, force=False, delay=0):
        """delay: warn players in the game first and act after this many seconds, even if they stay."""
        if type(force) is not bool or type(delay) is not int or delay not in (0, *DELAYS) or (force or delay) and action not in CONFIRMED:
            raise ValueError("Invalid request")
        if action not in ("start", "save", "backup", "day", *CONFIRMED) and not (action == "broadcast" and message is not None):
            raise ValueError("Unsupported action")
        if not self.ctl.lock.acquire(blocking=False):
            raise ValueError("Controller busy; try again")
        try:
            if not self.ctl.enabled or self.ctl.reserved():
                raise ValueError("Controller is read-only or maintenance or an update is pending")
            if action in CONFIRMED and not self.stop_protected():
                raise ValueError(STOP_UNPROTECTED)
            roster = self.roster(target)
            with self.lock:
                if self.closing or self.job and self.job["state"] == "running":
                    raise ValueError("Controller busy; try again")
                if action in CONFIRMED:
                    challenge = self.challenge
                    self.challenge = None  # one attempt, even if invalid
                    if (not challenge or not isinstance(token, str) or not hmac.compare_digest(token, challenge[0])
                            or ((action, target), roster, confirmation) != challenge[1:4] or self.clock() >= challenge[4] or challenge[5] != actor()):
                        raise ValueError("Confirmation expired or invalid; review the target again")
                self.job = {"id": secrets.token_hex(8), "action": action, "target": target, "state": "running"}
            ident = self.job["id"]
        finally:
            self.ctl.lock.release()
        self.spawn(lambda: self.execute(ident, action, target, roster, message, force, delay))
        return {"accepted": True, "id": ident}

    def execute(self, ident, action, target, roster, message=None, force=False, delay=0):
        ok = False
        acquired = self.ctl.lock.acquire(blocking=False)
        try:
            if not acquired:
                self.note("Action refused: another operation started", "warning")
                return
            with self.lock:
                if self.closing:
                    return
            if (not self.ctl.enabled or self.ctl.reserved() or self.roster(target) != roster
                    or (action in CONFIRMED and not self.stop_protected())):
                self.note("Action refused: configuration changed", "warning")
                return
            names = [name for name, _ in roster]
            label = f"{action} after a countdown" if delay else f"forced {action}" if force else action
            self.note(f"{label.capitalize()} requested" + (f" by {actor()}" if actor() and actor() != OWNER else ""), "warning" if force or delay else "info", names)
            by = f" by {actor()}" if actor() and actor() != OWNER else ""
            self.ctl.say(f"Web console: {label} requested for {', '.join(names)}{by}")
            if action == "broadcast":
                ok = self.ctl.announce(names, message, source="web")
                return
            if action == "day":
                ok = self.ctl.make_day(names, source="web")
                return
            if action == "restart" or delay or action == "save" and target == "all":
                # Skip maps that are offline: a save would fail, and a restart would start them.
                states = {name: self.ctl.state(name) for name in names}
                if any(state not in ("running", "offline") for state in states.values()):
                    self.note(f"{action.capitalize()} refused: map state transitional or unknown", "warning", names)
                    return
                names = [name for name in names if states[name] == "running"]
                if not names:
                    self.note(f"No running maps to {action}", "info")
                    ok = True
                    return
            if delay:
                ok = self.scheduler.queue_manual(action, target, delay, names=names, source="web")
                return
            # Force skips only the player check; saving and all other gates still apply.
            ok = self.ctl.run(action, names, source="web", force_players=force)
            if ok and action == "start" and target == "all":
                self.guard.unlink(missing_ok=True)
        except Exception as exc:
            # Countdown refusals are fixed texts of our own.
            self.note(f"Countdown not started: {exc}" if delay and type(exc) is ValueError else "Action failed; inspect the Pterodactyl console", "error")
        finally:
            if acquired:
                self.ctl.lock.release()
            with self.lock:
                if self.job and self.job["id"] == ident:
                    self.job["state"] = "completed" if ok else "failed"

    def cancel_countdown(self):
        if not self.scheduler or not self.scheduler.countdown():
            raise ValueError("There is no countdown to cancel")
        if not self.scheduler.cancel_manual():
            raise ValueError("The countdown was already over")
        return {"accepted": True}

    def start(self):
        console = self

        class Handler(http.server.BaseHTTPRequestHandler):
            # Do not log Authorization, request paths or request bodies.
            def log_message(self, *_):
                pass

            def setup(self):
                self.request.settimeout(8)
                super().setup()

            def send(self, code, body, content_type="application/json", *, authenticate=False):
                raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
                self.send_response(code)
                if authenticate:
                    self.send_header("WWW-Authenticate", 'Basic realm="ARK Controller", charset="UTF-8"')
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                self.end_headers()
                self.wfile.write(raw)

            def authorized(self):
                # The client address was already checked before this thread existed.
                if self.headers.get_all("Host") != [console.settings["host"]]:
                    console.rejected("Host header does not match origin", self.client_address[0])
                    self.send(403, {"error": "Forbidden"})
                    return False
                auth = self.headers.get_all("Authorization")
                self.person = console.access.identify(auth[0]) if auth and len(auth) == 1 else None
                if not self.person:
                    if auth:  # browsers always probe once without credentials
                        console.rejected("invalid credentials", self.client_address[0])
                    self.send(401, {"error": "Authentication required"}, authenticate=True)
                    return False
                if not self.person.may(self.command, self.path):
                    return self.forbidden()
                return True

            def forbidden(self):
                with acting(self.person.name):
                    console.rejected("role does not allow this", self.client_address[0])
                self.send(403, {"error": "You may not do this"})
                return False

            def do_GET(self):
                if not self.authorized():
                    return
                if self.path in ASSETS:
                    self.send(200, *ASSETS[self.path])
                elif self.path == "/api/state":
                    self.send(200, console.limited(console.snapshot(), self.person))
                elif self.path == "/api/status":
                    self.send(200, console.status_page())
                elif self.path in ("/api/settings", "/api/settings?refresh=1"):
                    self.send(200, console.game_settings(refresh=self.path.endswith("=1")))
                elif self.path in ("/api/mods", "/api/mods?refresh=1"):
                    self.send(200, console.mod_page(refresh=self.path.endswith("=1")))
                elif self.path == "/api/users":
                    self.send(200, {**console.access.view(), "maps": list(console.ctl.servers)})
                elif self.path == "/api/discord" and console.bot:
                    self.send(200, console.bot.view())
                elif self.path == "/api/schedules":
                    self.send(200, console.schedule_page())
                elif self.path == "/api/backups":
                    self.send(200, console.backup_page())
                elif self.path in ("/api/players", "/api/players?refresh=1"):
                    self.send(200, console.player_list(refresh=self.path.endswith("=1")))
                elif self.path == "/api/profiles":
                    self.send(200, console.profile_list())
                elif self.path.partition("?")[0] == "/api/history":
                    try:
                        self.send(200, console.history(self.path.partition("?")[2], self.person))
                    except ValueError:
                        self.send(400, {"error": "Invalid request"})
                else:
                    self.send(404, {"error": "Not found"})

            def do_POST(self):
                if not self.authorized():
                    return
                if (self.headers.get_all("Origin") != [console.settings["origin"]]
                        or self.headers.get_all("X-CSRF-Token") != [console.token_for(self.person)]):
                    console.rejected("origin or CSRF check failed", self.client_address[0])
                    self.send(403, {"error": "Origin or CSRF check failed"})
                    return
                try:
                    lengths = self.headers.get_all("Content-Length")
                    if (self.headers.get("Transfer-Encoding") or not lengths or len(lengths) != 1
                            or self.headers.get("Content-Type") != "application/json"):
                        raise ValueError("Invalid request")
                    size = int(lengths[0])
                    if not 0 < size <= 65536:  # a profile can name many settings
                        raise ValueError("Invalid request size")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError("Invalid request")
                    if not console.permitted(self.person, self.path, data):
                        self.forbidden()
                        return
                    self.answer(data)
                except (ValueError, TypeError, UnicodeError) as exc:
                    # Do not echo malformed JSON or caller-supplied values.
                    self.send(409, {"error": str(exc) if type(exc) is ValueError and not isinstance(exc, json.JSONDecodeError) else "Invalid request"})

            def answer(self, data):
                with acting(self.person.name):
                    if self.path == "/api/prepare" and set(data) == {"action", "target"}:
                        self.send(200, console.prepare(data["action"], data["target"]))
                    elif self.path == "/api/action" and set(data) <= {"action", "target", "token", "confirmation", "force", "delay"} and {"action", "target"} <= set(data):
                        self.send(202, console.submit(**data))
                    elif self.path == "/api/countdown/cancel" and not data:
                        self.send(200, console.cancel_countdown())
                    elif self.path == "/api/settings/preview" and set(data) == {"name", "value", "maps"}:
                        self.send(200, console.plan_setting(data["name"], data["value"], data["maps"]))
                    elif self.path == "/api/settings/undo" and set(data) == {"ids"}:
                        self.send(200, console.plan_undo(data["ids"]))
                    elif self.path.startswith("/api/users/") and (answer := console.user_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/discord/") and (answer := console.bot_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/mods/") and (answer := console.mod_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/schedules/") and (answer := console.schedule_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/backups/") and (answer := console.backup_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/players/") and (answer := console.player_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path.startswith("/api/profiles/") and (answer := console.profile_post(self.path, data)) is not None:
                        self.send(200, answer)
                    elif self.path == "/api/settings/save" and set(data) == {"token"}:
                        self.send(202, console.save_setting(data["token"]))
                    elif self.path == "/api/settings/cancel" and set(data) == {"id"}:
                        self.send(200, console.cancel_setting(data["id"]))
                    elif self.path == "/api/broadcast" and set(data) == {"target", "message"}:
                        self.send(202, console.submit("broadcast", data["target"], message=announcement_text(data["message"])))
                    else:
                        self.send(404, {"error": "Unknown request"})

        self.httpd = BoundedServer((self.settings["bind"], self.settings["port"]), Handler,
                                   clients=self.settings["clients"], say=self.ctl.say, rejected=self.rejected)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.note("Web console ready", "success")

    def close(self):
        with self.lock:
            self.closing = True
            self.challenge = None
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


def start_web(ctl, monitor, guard, root, scheduler=None, inventory=None, settings_reader=None, editor=None, recovery=None, profiles=None, whitelist=None):
    try:
        settings = load_settings(root)
        if settings is None:
            return None
        web = WebConsole(ctl, monitor, guard, settings)
        web.scheduler, web.inventory, web.settings_reader, web.editor, web.recovery, web.profiles = scheduler, inventory, settings_reader, editor, recovery, profiles
        web.whitelist = whitelist
        previous = ctl.event_sink

        def dispatch(event):
            web.publish(event)
            if previous:
                previous(event)

        web.start()
        ctl.event_sink = dispatch
        ctl.say("Private web console enabled.")
        return web
    except (ValueError, OSError) as exc:
        # Never show decoding errors: they can contain bytes of the password.
        if isinstance(exc, UnicodeError):
            detail = "config/webui.json or secrets/webui.key contains unreadable characters"
        elif isinstance(exc, json.JSONDecodeError):
            detail = f"config/webui.json is not valid JSON (line {exc.lineno})"
        elif isinstance(exc, OSError):
            detail = f"{exc.strerror or type(exc).__name__}; check the files and whether the port is free"
        else:
            detail = str(exc)
        ctl.say(f"Web console not started: {detail}")
        return None
    except Exception:
        ctl.say("Web console not started: check config/webui.json, secrets/webui.key and listener configuration.")
        return None
