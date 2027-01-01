# SPDX-License-Identifier: GPL-3.0-only
"""Tell a crash from a deliberate stop, and optionally start a crashed map again.

A map that is down is only called crashed when the activity log of the panel shows that nobody
stopped it. When that log cannot be read the cause is unknown, and an unknown cause never leads
to a start. Wings restarts most crashes itself; this handles the ones that stay down.
"""
import datetime

from ark_maintenance import active_mode

CONFIRM_SECONDS = 180  # Wings delivers clicks in the panel to the activity log with a delay
UNREADABLE_SECONDS = 900
PAUSES = (180, 600, 1800)  # before the first, second and third attempt
WINDOW_SECONDS = 6 * 3600
MARGIN_SECONDS = 30
ASK_SECONDS = 30  # between two requests for the activity log
DELIBERATE = ("server:power.stop", "server:power.kill", "server:power.restart")


def restart_mode(spec):
    mode = spec.get("crash_restart", "off")
    if mode not in ("off", "on"):
        raise ValueError("crash_restart must be off or on")
    return mode


class CrashRecovery:
    def __init__(self, ctl, monitor):
        self.ctl, self.monitor = ctl, monitor
        self.maps = {}  # server ID -> what was seen since the last power action of this controller
        monitor.after_poll = self.tick

    def tick(self):
        """Runs in the health thread after every round of observations."""
        with self.monitor.lock:
            records = {name: dict(record) for name, record in self.monitor.records.items()}
        servers = self.ctl.servers
        wanted = self.ctl.journal.desired()
        known = {servers[name]["id"] for name in records if name in servers}
        for sid in set(self.maps) - known:
            del self.maps[sid]
        for name, record in records.items():
            spec = servers.get(name)
            if not spec:
                continue
            sid = spec["id"]
            if not spec.get("enabled", True) or wanted.get(sid) != "online":
                self.maps.pop(sid, None)
                continue
            seen = self.observe(sid, record)
            if seen["incident"]:
                self.handle(name, sid, spec, seen)

    def observe(self, sid, record):
        with self.ctl.intent_lock:
            revision, intent = self.ctl.intent_revisions.get(sid, 0), self.ctl.intents.get(sid)
        seen = self.maps.get(sid)
        if not seen or seen["revision"] != revision:
            started = self.ctl.wall() - (self.ctl.clock() - intent[1]) if intent and intent[0] == "online" else None
            seen = self.maps[sid] = {"revision": revision, "started": started, "up": None, "uptime": None, "stopping": False,
                                     "sample": None, "incident": None}
        if seen["sample"] is not None and record["sample_time"] <= seen["sample"]:
            return seen
        seen["sample"] = record["sample_time"]
        now, state, incident = self.ctl.wall(), record["panel_state"], seen["incident"]
        if state in ("running", "starting"):
            uptime = record["metrics"].get("uptime")
            if incident and incident["kind"] == "offline":
                # Back without this controller. Before the map was ever seen up, that is just a slow start.
                seen["incident"] = {**incident, "kind": "restarted", "back": now} if incident["seen"] and not incident["cause"] else None
            elif not incident and seen["up"] and uptime is not None and seen["uptime"] is not None and uptime < seen["uptime"]:
                seen["incident"] = self.incident("restarted", seen, now)
            seen.update(up=now, uptime=uptime if uptime is not None else seen["uptime"], stopping=False)
        elif state == "stopping":
            seen["stopping"] = True
        elif state == "offline" and not (incident and incident["kind"] == "offline"):
            if seen["up"] or seen["started"] is not None:
                seen["incident"] = self.incident("offline", seen, now)
            seen["uptime"] = None
        return seen

    @staticmethod
    def incident(kind, seen, now):
        start = max(filter(None, (seen["up"] - MARGIN_SECONDS if seen["up"] else None, seen["started"])))
        return {"kind": kind, "seen": bool(seen["up"]), "from": start, "since": now, "back": now if kind == "restarted" else None,
                "stopping": seen["stopping"], "cause": None, "asked": None, "ended": False}

    def cause(self, sid, incident):
        """panel, stopped, crash, unknown, or None to look again later."""
        now = self.ctl.wall()
        if incident["asked"] is not None and now - incident["asked"] < ASK_SECONDS:
            return None
        incident["asked"] = now
        try:
            history = self.ctl.api.power_history(sid)
        except Exception as exc:
            if "HTTP 403" in str(exc) or incident["cause"] is None and now - incident["since"] >= UNREADABLE_SECONDS:
                return "unknown"
            return None
        until = incident["back"] if incident["kind"] == "restarted" else float("inf")
        if any((event in DELIBERATE or "reinstall" in event) and incident["from"] <= at <= until for event, at in history):
            return "panel"
        # Tasks of the panel's own schedules are not in the log, but they do stop the map in the normal way.
        return "stopped" if incident["stopping"] else "crash"

    def handle(self, name, sid, spec, seen):
        incident, now = seen["incident"], self.ctl.wall()
        if incident["ended"] or now - incident["since"] < CONFIRM_SECONDS:
            return
        if incident["cause"] is None:
            cause = self.cause(sid, incident)
            if cause is None:
                return
            incident["cause"] = cause
            self.report(name, spec, incident)
            if incident["kind"] == "restarted":
                seen["incident"] = None
                return
        if incident["cause"] != "crash" or restart_mode(spec) != "on":
            incident["ended"] = True
            return
        self.restart(name, sid, seen)

    def report(self, name, spec, incident):
        cause, restarted = incident["cause"], incident["kind"] == "restarted"
        if cause == "crash":
            if restarted:
                self.ctl.emit("map_crash_restarted", map=name, reason="the map went down and was started again outside this controller")
            else:
                self.ctl.emit("map_crashed", map=name, reason="went down without a stop in the panel" if incident["seen"] else
                              "did not come online after a start")
        elif cause == "unknown":
            self.ctl.say(f"{name}: went down, but the cause is unknown because the activity log of the panel cannot be read. "
                         "Give the API account the permission Activity > Read on this map.")
            if restart_mode(spec) == "on" and not restarted:
                self.ctl.emit("map_restart_stopped", map=name, reason="cause unknown; the activity log cannot be read")
        elif not restarted:
            self.ctl.emit("map_stopped_outside", map=name, reason="stopped in the panel" if cause == "panel" else
                          "stopped normally, but not by this controller")

    def due(self, name, incident):
        """(attempts so far, time of the next attempt or None after the last one)"""
        attempts = self.ctl.journal.recovery_starts(name, self.ctl.wall() - WINDOW_SECONDS)
        if len(attempts) >= len(PAUSES):
            return len(attempts), None
        due = incident["since"] + PAUSES[0]
        return len(attempts), max(due, attempts[0] + PAUSES[len(attempts)]) if attempts else due

    def held(self):
        """In the modes away and paused nothing starts by itself."""
        return active_mode(self.ctl.config, datetime.datetime.fromtimestamp(self.ctl.wall(), datetime.timezone.utc)) in ("away", "paused")

    def restart(self, name, sid, seen):
        incident = seen["incident"]
        if self.held():
            return
        if not self.ctl.lock.acquire(blocking=False):
            return
        try:
            if (self.monitor.stop_event.is_set() or not self.ctl.enabled or self.ctl.reserved() or self.ctl.journal.failed
                    or self.ctl.intent_revisions.get(sid, 0) != seen["revision"]):
                return  # look again in the next round
            attempts, due = self.due(name, incident)
            if due is None:
                incident["ended"] = True
                self.ctl.emit("map_restart_stopped", map=name, reason=f"{attempts} automatic starts in {WINDOW_SECONDS // 3600} hours; start the map yourself when the cause is solved")
                return
            if self.ctl.wall() < due:
                return
            # Minutes may have passed since the first look: ask again whether someone stopped it.
            cause = self.cause(sid, incident)
            if cause != "crash":
                if cause:
                    incident["cause"] = cause
                    self.report(name, self.ctl.servers[name], incident)
                return
            self.ctl.say(f"{name}: automatic start {attempts + 1} of {len(PAUSES)} after a crash.")
            self.ctl.run("start", [name], source="recovery")
        finally:
            self.ctl.lock.release()

    # --- Display ---

    def note(self, name):
        """A fixed text for the dashboard and console, or None."""
        spec = self.ctl.servers.get(name)
        seen = self.maps.get(spec["id"]) if spec else None
        incident = seen and seen["incident"]
        if not incident or incident["kind"] != "offline" or not incident["seen"] and not incident["cause"]:
            return None
        if incident["cause"] is None:
            return "Down; looking for the cause"
        if incident["cause"] != "crash":
            return {"panel": "Stopped in the panel", "stopped": "Stopped outside this controller"}.get(incident["cause"], "Down; cause unknown")
        if restart_mode(spec) != "on":
            return "Crashed"
        attempts, due = self.due(name, incident)
        if due is None:
            return f"Crashed; not started again after {attempts} attempts"
        if not self.ctl.enabled or self.ctl.reserved() or self.ctl.journal.failed:
            return "Crashed; automatic start is waiting"
        if self.held():
            return "Crashed; automatic start is held back by the mode"
        minutes = max(0, round((due - self.ctl.wall()) / 60))
        return f"Crashed; automatic start {attempts + 1} of {len(PAUSES)} " + (f"in about {minutes} min" if minutes else "soon")

    def show(self):
        if not self.ctl.config.get("health", {}).get("enabled", False):
            self.ctl.say("Crash detection needs health monitoring; set health.enabled=true and use config reload.")
            return
        for name, spec in self.ctl.servers.items():
            attempts = self.ctl.journal.recovery_starts(name, self.ctl.wall() - WINDOW_SECONDS)
            self.ctl.say(f"{name}: automatic start after a crash is {restart_mode(spec)}"
                         + (f"; {len(attempts)} in the last {WINDOW_SECONDS // 3600} hours, last at "
                            f"{datetime.datetime.fromtimestamp(attempts[0]).strftime('%H:%M')}" if attempts else "")
                         + (f"; {self.note(name)}" if self.note(name) else ""))
