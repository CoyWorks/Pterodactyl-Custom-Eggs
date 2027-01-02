# SPDX-License-Identifier: GPL-3.0-only
"""Player-aware maintenance and persistent calendar scheduler for ARK SE."""
import copy
import datetime as dt
import json
import math
import pathlib
import re
import threading
import time
import unicodedata
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ark_access import acting, actor

ACTIONS = ("start", "stop", "restart", "save", "backup", "update")
DISRUPTIVE = ("stop", "restart")
POWER_ACTIONS = ("start", *DISRUPTIVE)
# An operating mode only holds back scheduled actions. It never starts or stops a map by itself.
MODES = {"normal": {"skips": (), "text": "all schedules run"},
         "keep-on": {"skips": ("stop",), "text": "scheduled stops are skipped"},
         "away": {"skips": ("start", "restart", "update"), "text": "scheduled starts and restarts are skipped"},
         "paused": {"skips": ACTIONS, "text": "no schedule runs"}}
PLAYER_DEFAULTS = {"enabled": False, "policy": "defer", "max_defer_seconds": 1800,
                   "force_after_deadline": False, "timeout_seconds": 5, "probe_interval_seconds": 10, "max_sample_age_seconds": 15,
                   "warnings_seconds": [300, 60, 10], "manual_force_delay_seconds": 300, "track": False, "join_hint": False}


def real_action(item):
    """The scheduled action update is a restart of only the maps that have something to update."""
    return "restart" if item["action"] == "update" else item["action"]


def goes_on(item, config):
    """Whether a scheduled action goes on when players are still online after the wait.

    A restart does, because players can come back at once. A stop only when asked for.
    """
    choice = item.get("when_online")
    if choice is None:
        return real_action(item) == "restart" or player_settings(config)["force_after_deadline"]
    return choice == "continue"


def player_settings(config):
    raw = config.get("players", {})
    if not isinstance(raw, dict) or set(raw) - set(PLAYER_DEFAULTS):
        raise ValueError("Invalid players configuration")
    value = {**PLAYER_DEFAULTS, **raw}
    for key in ("enabled", "force_after_deadline", "track", "join_hint"):
        if type(value[key]) is not bool:
            raise ValueError(f"players.{key} must be boolean")
    if value["policy"] not in ("defer", "skip"):
        raise ValueError("players.policy must be defer or skip")
    for key, low, high in (("max_defer_seconds", 0, 86400), ("timeout_seconds", 1, 30), ("probe_interval_seconds", 1, 60), ("max_sample_age_seconds", 1, 60), ("manual_force_delay_seconds", 1, 3600)):
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError(f"Invalid players.{key}")
    if value["track"] and not value["enabled"] or value["join_hint"] and not value["track"]:
        raise ValueError("players.track needs players.enabled, and players.join_hint needs players.track")
    warnings = value["warnings_seconds"]
    if (not isinstance(warnings, list) or len(warnings) > 10 or
            any(type(n) is not int or not 1 <= n <= 3600 for n in warnings) or len(set(warnings)) != len(warnings)):
        raise ValueError("players.warnings_seconds must contain distinct positive seconds (max 3600)")
    return value


def timezone(name):
    if name in ("UTC", "Etc/UTC"):
        return dt.timezone.utc
    return ZoneInfo(name)


def mode_settings(config):
    """{"name", "until"}: the chosen mode and when it ends by itself (a time with zone, or None)."""
    raw = (config.get("scheduler") or {}).get("mode", {})
    if not isinstance(raw, dict) or set(raw) - {"name", "until"} or raw.get("name", "normal") not in MODES:
        raise ValueError("scheduler.mode must have a known name")
    until = raw.get("until")
    if until is not None:
        try:
            until = dt.datetime.fromisoformat(until)
        except (TypeError, ValueError):
            until = None
        if until is None or until.tzinfo is None:
            raise ValueError("scheduler.mode.until must be a date and time with a time zone, such as 2027-01-10T08:00:00+00:00")
    return {"name": raw.get("name", "normal"), "until": until}


def active_mode(config, when):
    mode = mode_settings(config)
    return "normal" if mode["until"] and when >= mode["until"] else mode["name"]


def next_allowed(item, now, config):
    """The next time a schedule really runs, given the mode. None when the mode has no end."""
    due = next_run(item, now)
    if due and item["action"] in MODES[active_mode(config, due)]["skips"]:
        until = mode_settings(config)["until"]
        return next_run(item, until - dt.timedelta(seconds=1)) if until else None
    return due


def schedule_settings(config):
    raw = config.get("scheduler", {})
    if not isinstance(raw, dict) or set(raw) - {"enabled", "schedules", "mode"}:
        raise ValueError("Invalid scheduler configuration")
    mode_settings(config)
    enabled = raw.get("enabled", False)
    schedules = raw.get("schedules", [])
    if type(enabled) is not bool or not isinstance(schedules, list) or len(schedules) > 100:
        raise ValueError("Invalid scheduler enabled/schedules")
    ids = set()
    targets = {"all", *config["servers"], *config.get("groups", {})}
    for item in schedules:
        if not isinstance(item, dict) or set(item) - {"name", "action", "target", "time", "timezone", "days", "enabled", "when_online"}:
            raise ValueError("Invalid schedule")
        name = item.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_-]+", name) or name in ids:
            raise ValueError("Invalid or duplicate schedule name")
        ids.add(name)
        if item.get("action") not in ACTIONS or not isinstance(item.get("target"), str) or item["target"] not in targets:
            raise ValueError(f"{name}: invalid action or target")
        if not isinstance(item.get("time"), str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", item["time"]):
            raise ValueError(f"{name}: time must be HH:MM")
        days = item.get("days")
        if (not isinstance(days, list) or not days or any(type(x) is not int or not 1 <= x <= 7 for x in days)
                or len(set(days)) != len(days)):
            raise ValueError(f"{name}: days must be unique ISO weekdays (1=Monday)")
        if type(item.get("enabled", True)) is not bool:
            raise ValueError(f"{name}: enabled must be boolean")
        if item.get("when_online", "skip") not in ("continue", "skip"):
            raise ValueError(f"{name}: when_online must be continue or skip")
        try:
            timezone(item["timezone"])
        except (KeyError, TypeError, ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"{name}: invalid IANA timezone; install timezone data") from None
    return {"enabled": enabled, "schedules": schedules}


def count_players(reply):
    """Only explicit ASE empty response is zero. Anything ambiguous is unknown.

    Populated responses may be truncated/multipart; a recognized line still
    establishes presence (the count is a lower bound, not an exact census).
    """
    if not isinstance(reply, bytes):
        return None
    try:
        text = reply.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if text.casefold() == "no players connected":
        return 0
    lines = text.splitlines()
    if lines and all(re.fullmatch(r"\s*\d+\.\s+.+,\s*[^,\r\n]+\s*", line) for line in lines):
        return len(lines)
    return None


class PlayerAwareness:
    def __init__(self, ctl):
        self.ctl = ctl

    def observe(self, names):
        settings = player_settings(self.ctl.config)
        def one(name):
            state = self.ctl.state(name)
            if state == "offline":
                return 0
            if state != "running":
                return None
            try:
                reply = self.ctl.rcon.list_players(name, self.ctl.servers[name], timeout=settings["timeout_seconds"])
                return count_players(reply)
            except Exception:
                return None
        ok, values = self.ctl.parallel(one, names)
        return {name: values.get(name) for name in names}

    def allow(self, names, *, forced=False):
        if not player_settings(self.ctl.config)["enabled"] or forced:
            return True
        values = self.observe(names)
        present = [name for name, value in values.items() if value]
        unknown = [name for name, value in values.items() if value is None]
        if present or unknown:
            self.ctl.say("Maintenance blocked: players present or player state unknown.")
            for maps, reason in ((present, "players present"), (unknown, "player count unknown")):
                if maps:
                    self.ctl.emit("maintenance_blocked", maps=maps, reason=reason)
            return False
        return True

    def show(self, target):
        with self.ctl.lock:
            names = self.ctl.selected(target)
            for name, count in self.observe(names).items():
                detail = "unknown" if count is None else ("empty" if count == 0 else f"at least {count} player(s)")
                self.ctl.say(f"{name}: {detail}")

    def warn(self, names, seconds, *, require_running=False, action=None, maintenance_id=None):
        # Broadcast text is fixed and contains no player-identifying data.
        def one(name):
            state = self.ctl.state(name)
            if state == "running":
                self.ctl.rcon.broadcast(name, self.ctl.servers[name], seconds,
                                        timeout=player_settings(self.ctl.config)["timeout_seconds"])
            elif require_running:
                raise RuntimeError("Maintenance warning target not running")
        ok, _ = self.ctl.parallel(one, names)
        details = {"action": action, "maintenance_id": maintenance_id} if maintenance_id else {}
        self.ctl.emit("maintenance_warning", maps=list(names), seconds=seconds, broadcast_ok=ok, **details)
        return ok


ANNOUNCEMENT_LENGTH = 200


def announcement_text(message):
    """Return one safe line for ARK's Broadcast command, or raise ValueError."""
    if not isinstance(message, str) or len(message) > 1000:
        raise ValueError(f"Message must be text of 1-{ANNOUNCEMENT_LENGTH} characters")
    if any(unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in message.strip()):
        raise ValueError("Message must be a single line without control characters")
    message = message.translate(str.maketrans("\u2018\u2019\u201c\u201d\u2013\u2014", "''\"\"--"))
    # Reduce accents to plain letters; the game's RCON text encoding is not reliable.
    text = "".join(char for char in unicodedata.normalize("NFKD", message) if not unicodedata.combining(char))
    text = " ".join(text.split())
    if not text or len(text) > ANNOUNCEMENT_LENGTH:
        raise ValueError(f"Message must be text of 1-{ANNOUNCEMENT_LENGTH} characters")
    if not text.isascii():
        raise ValueError("Message contains unsupported characters, such as emoji")
    if "|" in text:
        raise ValueError("Message must not contain |, which can separate game commands")
    return text


def parse_delay(value):
    match = re.fullmatch(r"([0-9]{1,4})([sm])", value)
    if not match:
        raise ValueError("Delay must be 1s–3600s or 1m–60m")
    seconds = int(match[1]) * (60 if match[2] == "m" else 1)
    if not 1 <= seconds <= 3600:
        raise ValueError("Delay must be between 1 and 3600 seconds")
    return seconds


class DelayedMaintenance:
    """Single nonpersistent countdown, advanced by the scheduler's shared lock.

    All mutating controller operations are reserved while a countdown is pending.
    This avoids long unrelated operations delaying required warning milestones.
    """
    def __init__(self, ctl):
        self.ctl = ctl
        self.job = None

    def queue(self, action, target, seconds=None, *, names=None, source="console"):
        """names limits the target to these maps, such as only the running ones."""
        with self.ctl.lock:
            if self.job or self.ctl.reserved():
                raise ValueError("A delayed maintenance job is already pending")
            if action not in DISRUPTIVE or not self.ctl.enabled:
                raise ValueError("Delayed maintenance requires live stop/restart")
            settings = player_settings(self.ctl.config)
            seconds = settings["manual_force_delay_seconds"] if seconds is None else seconds
            if type(seconds) is not int or not 1 <= seconds <= 3600:
                raise ValueError("Invalid maintenance delay")
            if names is None:
                names = self.ctl.selected(target)
                if self.ctl.selected(target, include_disabled=True) != names:
                    raise ValueError("Every selected map must be enabled")
            if not names:
                raise ValueError("No maps selected")
            try:
                if any(self.ctl.state(n) != "running" for n in names):
                    raise ValueError("Every selected map must be running")
            except Exception:
                raise ValueError("Delayed maintenance requires confirmed running targets") from None
            # Announce first; give players the full period after the last initial
            # broadcast. Failed/unknown delivery never starts a power operation.
            maintenance_id = uuid.uuid4().hex[:12]
            if not self.ctl.players.warn(names, seconds, require_running=True, action=action, maintenance_id=maintenance_id):
                self.ctl.emit("maintenance_failed", action=action, maps=names, maintenance_id=maintenance_id, reason="initial broadcast failed")
                return False
            self.job = {"action": action, "names": names, "source": source, "user": actor(), "maintenance_id": maintenance_id,
                        "config": copy.deepcopy(self.ctl.config),
                        "intents": self.ctl.map_intent_versions(names),
                        "deadline": self.ctl.clock() + seconds,
                        "warnings": {n for n in settings["warnings_seconds"] if n < seconds}}
            self.ctl.manual_maintenance_pending = True
            self.ctl.emit("maintenance_countdown", action=action, maps=names, maintenance_id=maintenance_id, seconds=seconds, reason="manual forced countdown")
            return True

    def finish(self, kind, reason):
        job = self.job
        self.job = None
        self.ctl.manual_maintenance_pending = False
        if job:
            self.ctl.emit("maintenance_" + kind, action=job["action"], maps=job["names"], maintenance_id=job["maintenance_id"], reason=reason)

    def cancel(self, reason="operator cancelled"):
        with self.ctl.lock:
            if not self.job:
                self.ctl.say("No pending delayed maintenance.")
                return False
            self.finish("cancelled", reason)
            return True

    def show(self):
        with self.ctl.lock:
            if not self.job:
                self.ctl.say("No pending delayed maintenance.")
                return
            job = self.job
            remaining = max(0, math.ceil(job["deadline"] - self.ctl.clock()))
            self.ctl.say(f"Delayed forced {job['action']} [{', '.join(job['names'])}]: {remaining}s remaining.")

    def advance(self, *, stopping=lambda: False):
        # Called under the shared operation lock. Never replays after restart.
        job = self.job
        if not job:
            return
        names = job["names"]
        try:
            if (not self.ctl.enabled or self.ctl.config != job["config"]
                    or self.ctl.map_intent_versions(names) != job["intents"] or stopping()):
                self.finish("cancelled", "target state or configuration changed")
                return
            remaining = job["deadline"] - self.ctl.clock()
            if remaining > 0:
                due = {n for n in job["warnings"] if remaining <= n}
                if due:
                    announced = max(1, math.ceil(remaining))
                    if not self.ctl.players.warn(names, announced, require_running=True, action=job["action"], maintenance_id=job["maintenance_id"]):
                        self.finish("failed", "required broadcast failed")
                        return
                    # Do not stop sooner than the advertised remaining period,
                    # even if RCON delivery itself took several seconds.
                    job["deadline"] = max(job["deadline"], self.ctl.clock() + announced)
                    job["warnings"] -= due
                return
            if job["warnings"]:
                self.finish("failed", "countdown warning missed; no power signals sent")
                return
            if any(self.ctl.state(n) != "running" for n in names) or stopping():
                self.finish("cancelled", "target state changed or controller closing")
                return
            # Drop the reservation only while holding the operation lock, before
            # the existing fail-closed save/backup/shutdown implementation.
            self.ctl.manual_maintenance_pending = False
            with acting(job["user"]):
                ok = self.ctl.run(job["action"], names, force_players=True, source=job["source"])
            self.finish("completed" if ok else "failed", "operation succeeded" if ok else "operation refused or failed")
        except Exception:
            self.finish("failed", "delayed maintenance could not complete")


def next_run(item, now):
    """First occurrence only on repeated DST minutes; nonexistent minutes skipped."""
    zone = timezone(item["timezone"])
    local = now.astimezone(zone)
    hh, mm = map(int, item["time"].split(":"))
    for offset in range(9):
        day = local.date() + dt.timedelta(days=offset)
        if day.isoweekday() not in item["days"]:
            continue
        proposed = dt.datetime.combine(day, dt.time(hh, mm), tzinfo=zone).replace(fold=0)
        roundtrip = proposed.astimezone(dt.timezone.utc).astimezone(zone)
        if roundtrip.replace(tzinfo=None) != proposed.replace(tzinfo=None):
            continue
        if proposed.timestamp() > now.timestamp():
            return proposed
    return None


class Scheduler:
    """One loop, one shared controller operation lock, durable occurrence claims."""
    def __init__(self, ctl, path, atomic_write, *, wall=time.time):
        self.ctl, self.path, self.atomic_write, self.wall = ctl, pathlib.Path(path), atomic_write, wall
        self.pending = {}
        self.manual = DelayedMaintenance(ctl)
        self.outdated = None  # set by the update check: maps of a list that need a restart
        self.history = {}
        self.failed = False
        self.stop_event = threading.Event()
        self.thread = None
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text())
                if (not isinstance(data, dict) or data.get("version") != 1
                        or not isinstance(data.get("history"), dict)
                        or any(not isinstance(k, str) or not isinstance(v, dict) or
                               type(v.get("at")) not in (int, float) or
                               v.get("status") not in ("claimed", "deferred", "countdown", "completed", "failed", "skipped")
                               for k, v in data["history"].items())):
                    raise ValueError("invalid scheduler journal")
                self.history = data["history"]
                for value in self.history.values():
                    if value["status"] in ("claimed", "deferred", "countdown"):
                        value.update(status="skipped", reason="controller restarted; no replay")
                self.persist()
        except (OSError, ValueError, TypeError):
            self.failed = True
            ctl.say("Scheduler disabled: journal unreadable; review before enabling.")

    def persist(self):
        # Keep a rolling 45-day journal, including current-minute claims.
        cutoff = self.wall() - 45 * 86400
        self.history = {k: v for k, v in self.history.items() if v["at"] >= cutoff}
        self.atomic_write(self.path, (json.dumps({"version": 1, "history": self.history}, sort_keys=True) + "\n").encode())

    def mark(self, key, status, reason, **extra):
        previous = self.history.get(key, {})
        self.history[key] = {**previous, **extra, "at": self.wall(), "status": status, "reason": reason}
        try:
            self.persist()
        except OSError:
            self.failed = True
            self.ctl.say("Scheduler disabled: cannot persist journal.")
            return False
        if previous.get("status") != status:
            self.ctl.emit("schedule_" + status, schedule=extra.get("schedule", previous.get("schedule", "")),
                          reason=reason, maps=extra.get("maps", previous.get("maps", [])), status=status)
        return True

    def mode(self):
        return active_mode(self.ctl.config, dt.datetime.fromtimestamp(self.wall(), dt.timezone.utc))

    def skip(self, name):
        """Drop an action that is waiting for players or counting down. The schedule itself stays."""
        with self.ctl.lock:
            for key, job in list(self.pending.items()):
                if job["schedule"]["name"] == name:
                    self.mark(key, "skipped", "operator skipped it")
                    self.pending.pop(key, None)
                    return
        raise ValueError("This action is not waiting any more")

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-scheduler", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        if self.manual.job:
            self.manual.cancel("controller closing")

    def cancel_manual(self):
        """Cancel by an operator; players who were warned hear about it."""
        if not self.ctl.lock.acquire(timeout=5):
            raise ValueError("Too late to cancel, or the controller is busy; look at the activity")
        try:
            job = self.manual.job
            if not self.manual.cancel():
                return False
            self.ctl.announce(job["names"], "The announced maintenance is cancelled.", source=job["source"])
            return True
        finally:
            self.ctl.lock.release()

    def countdown(self):
        """The running countdown for display, or None."""
        job = self.manual.job
        return {"action": job["action"], "maps": list(job["names"]), "seconds": max(0, math.ceil(job["deadline"] - self.ctl.clock()))} if job else None

    def queue_manual(self, action, target, seconds=None, **options):
        with self.ctl.lock:
            if self.stop_event.is_set() or self.pending:
                raise ValueError("Scheduled maintenance is pending; wait or disable the schedule first")
            return self.manual.queue(action, target, seconds, **options)

    def loop(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                self.ctl.say("Scheduler cycle failed; no automatic retry of claimed jobs.")
            self.stop_event.wait(1)

    def tick(self):
        if self.stop_event.is_set() or not self.ctl.lock.acquire(blocking=False):
            return
        try:
            self.ctl.expire_update()
            if self.failed:
                self.manual.advance(stopping=self.stop_event.is_set)
                return
            settings = schedule_settings(self.ctl.config)
            if not settings["enabled"] or not self.ctl.enabled:
                for key in list(self.pending):
                    self.mark(key, "skipped", "scheduler or live mode disabled")
                    self.pending.pop(key, None)
                self.manual.advance(stopping=self.stop_event.is_set)
                return
            # Claim every occurrence due at the same sampled instant before
            # any state probe, warning, or long-running controller operation.
            now = self.wall()
            schedules = {s["name"]: s for s in settings["schedules"] if s.get("enabled", True)}
            due = []
            for item in schedules.values():
                current = dt.datetime.fromtimestamp(now, timezone(item["timezone"]))
                if current.fold or current.isoweekday() not in item["days"] or current.strftime("%H:%M") != item["time"]:
                    continue
                key = f"{item['name']}:{current.date().isoformat()}:{item['time']}"
                if key in self.history:
                    continue
                names = self.ctl.selected(item["target"])
                if not self.mark(key, "claimed", "schedule due", schedule=item["name"], maps=names):
                    return
                due.append((key, item, names))

            if self.ctl.update_pending():
                # Never start work that a controller update could cut off.
                for key, _, _ in due:
                    self.mark(key, "skipped", "controller update prepared")
                return

            if self.manual.job:
                # Claim calendar occurrences but never run them across a manual
                # countdown, including when the countdown expires in this tick.
                for key, _, _ in due:
                    self.mark(key, "skipped", "delayed manual maintenance reserved controller")
                if not self.stop_event.is_set():
                    self.manual.advance(stopping=self.stop_event.is_set)
                return

            # Older pending jobs retain precedence; release stale reservations.
            for key, job in list(self.pending.items()):
                if schedules.get(job["schedule"]["name"]) != job["schedule"]:
                    self.mark(key, "skipped", "schedule changed or disabled")
                    self.pending.pop(key, None)
                elif job["schedule"]["action"] in MODES[self.mode()]["skips"]:
                    self.mark(key, "skipped", f"mode is {self.mode()}")
                    self.pending.pop(key, None)
                elif player_settings(self.ctl.config) != job["policy"]:
                    self.mark(key, "skipped", "player policy changed")
                    self.pending.pop(key, None)
                if self.failed:
                    return

            reserved = {name for job in self.pending.values()
                        if real_action(job["schedule"]) in POWER_ACTIONS for name in job["names"]}
            for key, item, selected in due:
                names = list(selected)
                if item["action"] in MODES[self.mode()]["skips"]:
                    self.mark(key, "skipped", f"mode is {self.mode()}")
                    continue
                action = real_action(item)
                if action in DISRUPTIVE and not player_settings(self.ctl.config)["enabled"]:
                    self.mark(key, "skipped", "player awareness must be enabled for scheduled stop/restart")
                    continue
                if item["action"] == "update":
                    names = self.outdated(names) if self.outdated else []
                    if not names:
                        self.mark(key, "skipped", "nothing to update at the last check")
                        continue
                if action == "restart":
                    try:
                        states = {name: self.ctl.state(name) for name in names}
                    except Exception:
                        self.mark(key, "failed", "could not establish restart targets")
                        continue
                    if any(state not in ("offline", "running") for state in states.values()):
                        self.mark(key, "skipped", "restart target transitioning")
                        continue
                    names = [name for name in names if states[name] == "running"]
                if not names:
                    self.mark(key, "skipped", "no eligible maps")
                    continue
                if action in POWER_ACTIONS:
                    if reserved.intersection(names):
                        self.mark(key, "skipped", "overlapping scheduled power operation; earlier claim takes precedence")
                        continue
                    reserved.update(names)
                job = {"schedule": copy.deepcopy(item), "names": names, "ids": {n: self.ctl.sid(n) for n in names},
                       "deadline": now + player_settings(self.ctl.config)["max_defer_seconds"], "countdown": None,
                       "warned": set(), "policy": copy.deepcopy(player_settings(self.ctl.config)),
                       "selected": selected, "intent_versions": self.ctl.map_intent_versions(names),
                       "specs": {n: copy.deepcopy(self.ctl.servers[n]) for n in names},
                       "backup_policy": copy.deepcopy(self.ctl.config.get("backup", {}))}
                self.pending[key] = job
            if self.failed or self.stop_event.is_set():
                return
            # Execute serially, in claim order, with fresh time for each job.
            for key, job in list(self.pending.items()):
                self.advance(key, job, self.wall())
                if self.failed or self.stop_event.is_set():
                    return
        finally:
            self.ctl.lock.release()

    def advance(self, key, job, now):
        names, item = job["names"], job["schedule"]
        action = real_action(item)
        def finish(status, reason):
            self.mark(key, status, reason)
            self.pending.pop(key, None)
        if any(n not in self.ctl.servers or not self.ctl.servers[n].get("enabled", True)
               or self.ctl.sid(n) != job["ids"][n] for n in names):
            finish("skipped", "target roster changed")
            return
        if set(self.ctl.selected(item["target"])) != set(job["selected"]) or any(
                self.ctl.servers[n] != job["specs"][n] for n in names):
            finish("skipped", "target selection or configuration changed")
            return
        if self.ctl.config.get("backup", {}) != job["backup_policy"]:
            finish("skipped", "backup policy changed")
            return
        forced = False
        if action in POWER_ACTIONS and self.ctl.map_intent_versions(names) != job["intent_versions"]:
            finish("skipped", "target map power intent changed during maintenance wait")
            return
        if action in DISRUPTIVE:
            settings = player_settings(self.ctl.config)
            if not settings["enabled"]:
                finish("skipped", "player awareness disabled")
                return
            if (0 <= now - job.get("sample_at", float("-inf")) < settings["max_sample_age_seconds"]
                    and now < job.get("next_probe", 0) and (job["countdown"] is None or now < job["countdown"])):
                present = job.get("present", True)
            else:
                present = any(value != 0 for value in self.ctl.players.observe(names).values())
                job["present"] = present
                job["sample_at"] = now
                job["next_probe"] = now + settings["probe_interval_seconds"]
            forced = present and now >= job["deadline"] and goes_on(item, self.ctl.config)
            if present and not forced:
                if settings["policy"] == "skip" or now >= job["deadline"]:
                    finish("skipped", "players present or unknown")
                else:
                    job["countdown"] = None
                    job["warned"].clear()
                    if self.history[key]["status"] != "deferred":
                        self.mark(key, "deferred", "players present or unknown")
                        latest = job["deadline"] - now + max(settings["warnings_seconds"], default=0)
                        if goes_on(item, self.ctl.config) and latest <= 3600:
                            # Players know at once that it comes; the real countdown follows after the wait.
                            self.ctl.players.warn(names, max(1, math.ceil(latest / 60)) * 60)
                return
            warnings = sorted(settings["warnings_seconds"], reverse=True)
            if job["countdown"] is None:
                job["countdown"] = now + (warnings[0] if warnings else 0)
                if not self.mark(key, "countdown", "forced after deadline" if forced else "maps empty"):
                    return
            remaining = max(0, job["countdown"] - now)
            if remaining > 0:
                due = [n for n in warnings if remaining <= n and n not in job["warned"]]
                if due:
                    # If ticks were delayed, announce remaining time once, not every missed warning.
                    self.ctl.players.warn(names, max(1, int(remaining)))
                    job["warned"].update(due)
                return
            if action == "restart":
                try:
                    if any(self.ctl.state(n) != "running" for n in names):
                        finish("skipped", "restart target no longer running")
                        return
                except Exception:
                    finish("failed", "restart state unknown")
                    return
        if self.failed or self.stop_event.is_set():
            return
        try:
            ok = self.ctl.run(action, names, force_players=forced, source="scheduler")
        except Exception:
            ok = False
        if ok and item["action"] == "update":
            self.outdated(names, done=True)
        finish("completed" if ok else "failed", "operation succeeded" if ok else "operation refused or failed")

    def show(self, history=False):
        with self.ctl.lock:
            if history:
                for key, value in list(sorted(self.history.items(), key=lambda it: it[1]["at"], reverse=True))[:20]:
                    self.ctl.say(f"{key}: {value['status']} ({value.get('reason', '')})")
            else:
                settings = schedule_settings(self.ctl.config)
                self.ctl.say(f"Scheduler: {'enabled' if settings['enabled'] and not self.failed else 'disabled'}")
                now = dt.datetime.fromtimestamp(self.wall(), dt.timezone.utc)
                for item in settings["schedules"]:
                    due = next_allowed(item, now, self.ctl.config) if item.get("enabled", True) else None
                    targets = ", ".join(self.ctl.selected(item["target"])) or "(none)"
                    self.ctl.say(f"{item['name']}: {item['action']} {item['target']} [{targets}] | "
                                 f"timezone={item['timezone']} | next {due.isoformat() if due else 'disabled' if not item.get('enabled', True) else 'skipped by mode ' + self.mode()}")
                    if real_action(item) in DISRUPTIVE:
                        policy = player_settings(self.ctl.config)
                        self.ctl.say(f"  players={'enabled' if policy['enabled'] else 'disabled (job blocked)'} "
                                     f"policy={policy['policy']} max_defer={policy['max_defer_seconds']}s "
                                     f"then={'continue' if goes_on(item, self.ctl.config) else 'skip'} warnings={policy['warnings_seconds']} "
                                     f"backup={self.ctl.config.get('backup', {}).get('policy', 'off')}")
