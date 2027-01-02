# SPDX-License-Identifier: GPL-3.0-only
"""Narrow host-backup spool client and optional outbound Discord delivery."""
import hashlib
import hmac
import ipaddress
import json
import math
import os
import tempfile
import pathlib
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# The release build replaces this with the version of the release tag.
CONTROLLER_VERSION = "0.10.0-dev"
USER_AGENT = f"CoyWorks-ARK-Cluster-Controller/{CONTROLLER_VERSION}"
DISCORD_DRAIN_SECONDS = 5


class TransientMetadataError(RuntimeError):
    """A retryable metadata observation failure, not an integrity failure."""


BACKUP_DEFAULTS = {"enabled": False, "method": "bridge", "verify": True, "retain": None, "spool_path": "/ark-backup-bridge", "timeout_seconds": 180,
                   "policy": "off", "coordinated_restart": False, "offsite": None}


def check_retain(retain, name):
    if (not isinstance(retain, dict) or set(retain) != {"last", "daily", "weekly"}
            or any(type(amount) is not int or not 0 <= amount <= 100 for amount in retain.values()) or retain["last"] < 1):
        raise ValueError(f"{name} needs last (1 or more), daily and weekly, each at most 100")


def offsite_settings(raw):
    """Checked settings with defaults, or None."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - {"endpoint", "region", "bucket", "prefix", "retain"}:
        raise ValueError("backup.offsite needs endpoint, region and bucket, and can have prefix and retain")
    value = {"prefix": "ark-cluster", "retain": None, **raw}
    try:
        url = urllib.parse.urlsplit(value.get("endpoint") or "")
        private = url.scheme == "http" and ipaddress.ip_address(url.hostname or "").is_private
        bad = url.scheme != "https" and not private or not url.hostname or url.username or url.query or url.fragment or url.path not in ("", "/") or url.port == 0
    except (ValueError, TypeError, AttributeError):
        bad = True
    if bad:
        raise ValueError("backup.offsite.endpoint must be an https address without a path; http only for a private IP address")
    for key, form in (("region", r"[a-z0-9-]{1,50}"), ("bucket", r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"), ("prefix", r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+){0,5}")):
        if not isinstance(value.get(key), str) or not re.fullmatch(form, value[key]) or len(value[key]) > 200:
            raise ValueError(f"backup.offsite.{key} is missing or has characters that are not allowed")
    if value["retain"] is not None:
        check_retain(value["retain"], "backup.offsite.retain")
    return value


def backup_settings(config):
    raw = config.get("backup", {})
    if not isinstance(raw, dict) or set(raw) - set(BACKUP_DEFAULTS):
        raise ValueError("Invalid backup configuration")
    value = {**BACKUP_DEFAULTS, **raw}
    if type(value["enabled"]) is not bool or type(value["coordinated_restart"]) is not bool:
        raise ValueError("Invalid backup flags")
    if value["method"] not in ("bridge", "panel") or type(value["verify"]) is not bool:
        raise ValueError("backup.method must be bridge or panel, and backup.verify true or false")
    if value["retain"] is not None:
        check_retain(value["retain"], "backup.retain")
        if value["method"] != "panel":
            raise ValueError("backup.retain only works with backup.method panel; the bridge has its own setting")
    if value["method"] == "panel" and value["coordinated_restart"]:
        raise ValueError("backup.coordinated_restart needs the bridge; the panel cannot include the shared cluster folder")
    value["offsite"] = offsite_settings(value["offsite"])
    if value["offsite"] and (value["method"] != "panel" or not value["verify"]):
        raise ValueError("backup.offsite needs backup.method panel and backup.verify true")
    if value["policy"] not in ("off", "best-effort", "required"):
        raise ValueError("backup.policy must be off, best-effort or required")
    if not value["enabled"] and (value["policy"] != "off" or value["coordinated_restart"]):
        raise ValueError("Enable backup before configuring mandatory maintenance backups")
    if type(value["timeout_seconds"]) is not int or not 5 <= value["timeout_seconds"] <= 900:
        raise ValueError("Invalid backup.timeout_seconds")
    if not isinstance(value["spool_path"], str) or not pathlib.PurePosixPath(value["spool_path"]).is_absolute() or ".." in pathlib.PurePosixPath(value["spool_path"]).parts:
        raise ValueError("backup.spool_path must be an absolute mount path")
    return value


def sign(payload, secret):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hmac.new(secret, raw, hashlib.sha256).hexdigest()


def envelope(payload, secret):
    return {"payload": payload, "mac": sign(payload, secret)}


def verify_envelope(data, secret):
    if not isinstance(data, dict) or set(data) != {"payload", "mac"} or not isinstance(data["payload"], dict) or not isinstance(data["mac"], str):
        raise ValueError("Invalid authenticated message")
    if not hmac.compare_digest(sign(data["payload"], secret), data["mac"]):
        raise ValueError("Message authentication failed")
    return data["payload"]


def local_secret(path):
    value = pathlib.Path(path).read_bytes().rstrip(b"\r\n")
    if not value or len(value) > 4096 or b"\n" in value or b"\r" in value:
        raise ValueError("Invalid local secret file")
    return value


def spool_write(path, data):
    path = pathlib.Path(path)
    fd, temp = tempfile.mkstemp(prefix=".message-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o640)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        pathlib.Path(temp).unlink(missing_ok=True)


class BackupClient:
    def __init__(self, ctl, root, atomic_write, *, wall=time.time, clock=time.monotonic, sleep=time.sleep):
        self.ctl, self.root, self.atomic_write = ctl, pathlib.Path(root), atomic_write
        self.wall, self.clock, self.sleep = wall, clock, sleep

    def request(self, action, *, names=(), mode="independent", fresh_after=None, include_cluster=False, timeout=None):
        settings = backup_settings(self.ctl.config)
        if not settings["enabled"]:
            raise RuntimeError("Backup bridge disabled")
        spool = pathlib.Path(settings["spool_path"])
        if not (spool / "requests").is_dir() or not (spool / "responses").is_dir():
            raise RuntimeError("Backup bridge mount unavailable")
        secret = local_secret(self.root / "backup.key")
        request_id = uuid.uuid4().hex
        payload = {"id": request_id, "issued": self.wall(), "action": action, "maps": list(names),
                   "mode": mode, "fresh_after": fresh_after or {}, "include_cluster": include_cluster}
        request_path = spool / "requests" / (request_id + ".json")
        response_path = spool / "responses" / (request_id + ".json")
        spool_write(request_path, (json.dumps(envelope(payload, secret)) + "\n").encode())
        deadline = self.clock() + (settings["timeout_seconds"] if timeout is None else min(timeout, settings["timeout_seconds"]))
        while self.clock() < deadline:
            if response_path.is_file():
                if response_path.stat().st_size > 65536:
                    raise RuntimeError("Oversized backup bridge response")
                data = verify_envelope(json.loads(response_path.read_bytes()), secret)
                if data.get("id") == request_id and data.get("pending") is True:
                    self.sleep(min(1, max(0, deadline - self.clock())))
                    continue
                if data.get("id") != request_id or type(data.get("ok")) is not bool:
                    raise RuntimeError("Invalid backup response")
                if not data["ok"]:
                    request_path.unlink(missing_ok=True)
                    if action == "world_stat" and data.get("retryable") is True:
                        raise TransientMetadataError("World metadata temporarily unavailable")
                    raise RuntimeError("Backup bridge reported failure")
                if action == "backup":
                    if (data.get("verified") is not True or data.get("mode") != mode or
                            set(data.get("maps", [])) != set(names) or
                            data.get("include_cluster") is not include_cluster or not isinstance(data.get("archive"), str)):
                        raise RuntimeError("Unverified or mismatched restore point")
                request_path.unlink(missing_ok=True)
                return data
            self.sleep(min(1, max(0, deadline - self.clock())))
        raise TimeoutError("Backup bridge timed out; operation unconfirmed")

    def world_stat(self, name, *, timeout):
        data = self.request("world_stat", names=[name], timeout=timeout)
        if data.get("map") != name:
            raise RuntimeError("Mismatched bridge metadata response")
        return data

    def snapshot(self, names, *, mode="independent", fresh_after=None, include_cluster=False):
        try:
            for name in names:
                # The bridge has its own list of maps; an old entry would back up another server.
                if self.world_stat(name, timeout=60).get("server_id") != self.ctl.sid(name):
                    self.ctl.say(f"{name}: the bridge uses this name for another server; correct the ID in its configuration.")
                    raise RuntimeError("Mismatched server")
            result = self.request("backup", names=names, mode=mode, fresh_after=fresh_after, include_cluster=include_cluster)
            self.ctl.say(f"Backup verified: {result['archive']} ({mode})")
            self.ctl.emit("backup_completed", maps=list(names), mode=mode, archive=result["archive"])
            return True
        except Exception:
            self.ctl.say("Backup failed or unconfirmed; inspect backup bridge.")
            self.ctl.emit("backup_failed", maps=list(names), mode=mode, reason="backup failed or unconfirmed")
            return False

    def status(self, *, force=False):
        try:
            result = self.request("verify" if force else "status")
            for item in result.get("restore_points", [])[:20]:
                self.ctl.say(f"{item.get('archive', 'unknown')}: {item.get('mode')} maps={','.join(item.get('maps', []))} "
                             f"cluster={item.get('include_cluster')} verified={item.get('verified')} at={item.get('created_at')} "
                             f"checked={item.get('checked_at', 'unknown')}")
            for scope in result.get("scopes", []):
                self.ctl.say(f"Retention: {scope.get('mode')} maps={','.join(scope.get('maps', []))} "
                             f"cluster={scope.get('include_cluster')} verified={scope.get('verified_count')}/"
                             f"{scope.get('retain')} latest={scope.get('latest')}")
            if not result.get("restore_points"):
                self.ctl.say("No on-demand bridge restore points reported.")
            watchers = result.get("watcher_scopes")
            if watchers is None:
                self.ctl.say("Watcher status unsupported by this bridge version.")
            elif not watchers:
                self.ctl.say("No watcher stores configured.")
            else:
                for row in watchers:
                    label = row["map"] if row["scope"] == "independent-world" else "CrossARK"
                    if not row["available"]:
                        self.ctl.say(f"Watcher {label}: unavailable (read-only metadata)")
                        continue
                    self.ctl.say(f"Watcher {label} ({row['scope']}): SHA-256={row['sha256_count']} "
                                 f"legacy-CRC={row['legacy_crc_count']} invalid={row['invalid_count']} retain={row['retain']} "
                                 f"latest={row['latest']} archive={row['latest_archive']} "
                                 f"verification={row['latest_verification']} checked={row['checked_at']}")
        except Exception:
            self.ctl.say("Backup status unavailable.")


DISCORD_DEFAULTS = {"enabled": False, "destinations": {}, "dedup_seconds": 120,
                    "timeout_seconds": 5, "max_retries": 2, "min_interval_seconds": 1}


def discord_settings(config):
    data = config.get("discord", {})
    if not isinstance(data, dict) or set(data) - set(DISCORD_DEFAULTS):
        raise ValueError("Invalid discord configuration")
    value = {**DISCORD_DEFAULTS, **data}
    if type(value["enabled"]) is not bool:
        raise ValueError("discord.enabled must be boolean")
    for key, low, high in (("dedup_seconds", 0, 3600), ("timeout_seconds", 1, 15), ("max_retries", 0, 3), ("min_interval_seconds", 0, 60)):
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError(f"Invalid discord.{key}")
    destinations = value["destinations"]
    if not isinstance(destinations, dict) or len(destinations) > 10:
        raise ValueError("Invalid Discord destinations")
    for name, rule in destinations.items():
        events = rule.get("events") if isinstance(rule, dict) else rule
        severity = rule.get("min_severity", "info") if isinstance(rule, dict) else "info"
        if (not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_-]+", name) or not isinstance(events, list) or not events
                or (isinstance(rule, dict) and set(rule) - {"events", "min_severity"})
                or severity not in ("info", "warning", "error")
                or any(not isinstance(event, str) or not re.fullmatch(r"(?:[a-z][a-z0-9_]*\*?|\*)", event) for event in events)):
            raise ValueError("Invalid Discord destination/events")
    return value


class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def event_severity(kind):
    if kind.endswith(("_failed", "_timeout")) or kind in ("health_alert", "operation_interrupted", "cluster_problem", "setting_failed", "setting_uncertain", "mods_partly_changed", "map_crashed", "map_restart_stopped"):
        return "error"
    if kind.endswith(("_deferred", "_skipped", "_blocked", "_warning")) or kind in ("maintenance_countdown", "restore_started", "web_denied", "map_missing", "map_crash_restarted", "player_list_conflict", "restore_accepted"):
        return "warning"
    return "info"


def webhook_url(root, name, *, text=None):
    """Return a validated webhook address. Errors never contain the address."""
    url = text if text is not None else local_secret(pathlib.Path(root) / f"discord.{name}.key").decode("utf-8")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != "discord.com" or parsed.query or parsed.fragment
            or not re.fullmatch(r"/api(?:/v\d+)?/webhooks/\d+/[A-Za-z0-9_-]+", parsed.path)):
        raise ValueError("Invalid Discord webhook destination")
    return url


class DiscordNotifier:
    def __init__(self, ctl, root, *, clock=time.monotonic, opener=None):
        self.ctl, self.root, self.clock = ctl, pathlib.Path(root), clock
        self.opener = opener or urllib.request.build_opener(RejectRedirect())
        self.queue = queue.Queue(maxsize=100)
        self.stop_event = threading.Event()  # hard cancellation after drain deadline
        self.closing = threading.Event()
        self.thread = None
        self.seen = {}
        self.next_send = {}
        self.lock = threading.Lock()

    def start(self):
        with self.lock:
            if self.thread is None and not self.closing.is_set():
                self.thread = threading.Thread(target=self.loop, name="ark-discord", daemon=True)
                self.thread.start()

    def close(self):
        # No new messages after this point. Let the daemon finish accepted
        # messages, but do not wait indefinitely on a socket/DNS/rate limit.
        with self.lock:
            if self.closing.is_set():
                return
            self.closing.set()
            if self.thread is None and not self.queue.empty():
                self.thread = threading.Thread(target=self.loop, name="ark-discord", daemon=True)
                self.thread.start()
        if self.thread:
            self.thread.join(timeout=DISCORD_DRAIN_SECONDS)
        self.stop_event.set()
        with self.queue.all_tasks_done:
            unfinished = self.queue.unfinished_tasks
        if unfinished:
            self.ctl.say(f"Discord shutdown drain deadline reached: {unfinished} notification(s) queued or in flight; delivery unconfirmed.")

    @staticmethod
    def matches(kind, patterns):
        return any(pattern == "*" or pattern == kind or
                   (pattern.endswith("*") and kind.startswith(pattern[:-1])) for pattern in patterns)

    def publish(self, event, *, test=False):
        settings = discord_settings(self.ctl.config)
        if not settings["enabled"]:
            return 0
        # Render only named controller-generated fields, never secrets/player names.
        kind = str(event.get("kind", "event"))[:80]
        severity = event_severity(kind)
        parts = [severity.upper(), kind.replace("_", " ")]
        for field in ("version", "server", "setting", "map", "maps", "schedule", "maintenance_id", "action", "source", "status", "reason", "seconds", "broadcast_ok", "mode", "archive", "at"):
            if field in event:
                value = event[field]
                if isinstance(value, list):
                    value = ", ".join(str(x) for x in value)
                parts.append(f"{field}: {str(value)[:300]}")
        content = "**ARK SE:** " + " | ".join(parts)
        queued = 0
        with self.lock:
            if self.closing.is_set():
                return 0
            now = self.clock()
            self.seen = {key: when for key, when in self.seen.items() if now - when < settings["dedup_seconds"]}
            for name, rule in settings["destinations"].items():
                patterns = rule.get("events") if isinstance(rule, dict) else rule
                minimum = rule.get("min_severity", "info") if isinstance(rule, dict) else "info"
                levels = ("info", "warning", "error")
                if not test and (levels.index(severity) < levels.index(minimum) or not self.matches(kind, patterns)):
                    continue
                identity = (name, kind, event.get("version"), event.get("server"), event.get("setting"), event.get("map"), tuple(event.get("maps", [])), event.get("schedule"), event.get("status"), event.get("reason"), event.get("seconds"), event.get("action"), event.get("source"), event.get("maintenance_id"), event.get("broadcast_ok"))
                if not test and identity in self.seen:
                    continue
                try:
                    self.queue.put_nowait((name, content[:1900], settings))
                    self.seen[identity] = now
                    queued += 1
                except queue.Full:
                    self.ctl.say("Discord queue full; dropping notification.")
        return queued

    def loop(self):
        while not self.stop_event.is_set():
            if self.closing.is_set() and self.queue.empty():
                return
            try:
                name, content, settings = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                current = discord_settings(self.ctl.config)
                if current["enabled"] and name in current["destinations"]:
                    self.deliver(name, content, settings)
            except Exception:
                self.ctl.say(f"Discord notification failed for destination {name}.")
            finally:
                self.queue.task_done()

    def deliver(self, name, content, settings):
        url = webhook_url(self.root, name)
        body = json.dumps({"content": content, "allowed_mentions": {"parse": []}}).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
        for attempt in range(settings["max_retries"] + 1):
            if self.stop_event.is_set():
                return
            try:
                wait = max(0, self.next_send.get(name, 0) - self.clock())
                if wait > max(30, settings.get("min_interval_seconds", 1)):
                    raise RuntimeError("Discord delivery deferred beyond limit")
                if wait and self.stop_event.wait(wait):
                    return
                self.next_send[name] = self.clock() + settings.get("min_interval_seconds", 1)
                with self.opener.open(req, timeout=settings["timeout_seconds"]) as response:
                    response.read(1024)
                return
            except urllib.error.HTTPError as error:
                if error.code != 429 and error.code < 500:
                    raise RuntimeError("Discord rejected notification") from None
                try:
                    delay = float(error.headers.get("Retry-After", 2 ** attempt))
                    if not math.isfinite(delay) or delay < 0:
                        raise ValueError("Invalid retry delay")
                    delay = max(0.5, delay)
                    if error.code == 429:
                        self.next_send[name] = max(self.next_send.get(name, 0), self.clock() + delay)
                    if delay > 30:
                        raise RuntimeError("Discord retry deferred beyond delivery limit") from None
                except (TypeError, ValueError):
                    delay = 2 ** attempt
            except (urllib.error.URLError, TimeoutError, OSError):
                delay = 2 ** attempt
            if attempt >= settings["max_retries"]:
                break
            if self.stop_event.wait(delay):
                return
        raise RuntimeError("Discord delivery exhausted retries")
