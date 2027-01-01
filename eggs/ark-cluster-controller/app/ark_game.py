# SPDX-License-Identifier: GPL-3.0-only
"""Which build of the ARK server each map has, and which maps need a restart to update.

The installed build comes from Steam's own file on the server, the newest build from SteamCMD
information. Nothing is installed here: ARK servers update themselves while they start. The
Reinstall function of the panel is never used, because it can remove files of a server.
"""
import json
import re
import threading
import urllib.request

from ark_integrations import USER_AGENT, RejectRedirect
from ark_maintenance import schedule_settings
from ark_mods import mod_check_enabled

SERVER_APP = 376030
LATEST = f"https://api.steamcmd.net/v1/info/{SERVER_APP}"  # Steam has no public web address for this itself
MANIFEST = f"steamapps/appmanifest_{SERVER_APP}.acf"
CACHE_SECONDS, RETRY_SECONDS = 3600, 60
WATCH_SECONDS, FIRST_WATCH_SECONDS = 3 * 3600, 150
SETTLE_SECONDS = 1800  # an update can appear while a map is starting


def game_check_enabled(config):
    value = config.get("game_check", False)
    if type(value) is not bool:
        raise ValueError("game_check must be a boolean")
    return value


def fetch_latest(*, opener=None):
    """{"build", "at"} of the public branch."""
    request = urllib.request.Request(LATEST, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with (opener or urllib.request.build_opener(RejectRedirect())).open(request, timeout=30) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("The answer is too large")
    branch = json.loads(raw)["data"][str(SERVER_APP)]["depots"]["branches"]["public"]
    build, at = str(branch["buildid"]), str(branch["timeupdated"])
    if not re.fullmatch(r"[0-9]{1,15}", build) or not re.fullmatch(r"[0-9]{9,11}", at):
        raise ValueError("Unexpected answer")
    return {"build": int(build), "at": int(at)}


def parse_manifest(raw):
    text = raw.decode("utf-8", "replace")

    def value(name):
        found = re.search(rf'"{name}"\s+"([^"\r\n]{{0,80}})"', text, re.IGNORECASE)
        return found[1] if found else ""
    build, at = value("buildid"), value("LastUpdated")
    if not re.fullmatch(r"[0-9]{1,15}", build):
        raise ValueError("No build number in the file")
    branch = value("BetaKey")
    return {"build": int(build), "at": int(at) if re.fullmatch(r"[0-9]{9,11}", at) else None, "beta": branch.lower() not in ("", "public")}


class GameUpdates:
    def __init__(self, ctl, monitor, mods, *, fetch=fetch_latest):
        self.ctl, self.monitor, self.mods, self.fetch = ctl, monitor, mods, fetch
        self.lock = threading.Lock()
        self.latest = self.tried = None  # (time, answer) and the time of the last attempt
        self.installed = {}  # server ID -> {"start", "data"}; every read shows up in the panel's activity log
        self.checked = 0
        self.reasons = {}  # alias -> why a restart is useful, from the last check
        self.stop_event = threading.Event()
        self.thread = None

    def newest(self, *, refresh=False):
        with self.lock:
            now = self.ctl.clock()
            if self.latest and now - self.latest[0] < (RETRY_SECONDS if refresh else CACHE_SECONDS):
                return self.latest[1], None
            if self.tried is not None and now - self.tried < RETRY_SECONDS and not self.latest:
                return None, "The newest version is not known; try again in a minute"
            self.tried = now
            try:
                self.latest = (now, self.fetch())
            except Exception as exc:
                return self.latest and self.latest[1], f"The newest version is not known ({type(exc).__name__})"
            return self.latest[1], None

    def read(self, alias, *, refresh=False):
        """The installed build; read again only after a start of the map or on request."""
        sid, started = self.ctl.sid(alias), self.mods.started(alias)
        known = self.installed.get(sid)
        same = known and (known["start"] == started or known["start"] and started and abs(known["start"] - started) < 120)
        if same and not refresh:
            return known["data"]
        try:
            data = parse_manifest(self.ctl.api.file_contents(sid, MANIFEST, max_bytes=65536))
        except Exception as exc:
            data = {"error": "no permission to read files" if "HTTP 403" in str(exc) else "not readable"}
        if known and "build" in known["data"] and "build" in data and data["build"] != known["data"]["build"]:
            self.ctl.say(f"{alias}: the game was updated (build {known['data']['build']} to {data['build']}).")
            self.ctl.emit("game_updated", map=alias)
        self.installed[sid] = {"start": started, "data": data}
        return data

    def view(self, *, refresh=False):
        newest, error = self.newest(refresh=refresh)
        try:
            auto = {item["identifier"]: item.get("auto_update") for item in self.ctl.api.servers()}
        except Exception:
            auto = {}
        rows = []
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            data, started = self.read(alias, refresh=refresh), self.mods.started(alias)
            if "error" in data or data["beta"] or not newest:
                state = "unknown"
            else:
                state = "old" if data["build"] < newest["build"] else "current"
            rows.append({"map": alias, "build": data.get("build"), "updated": data.get("at"), "state": state, "running": started is not None,
                         "auto": auto.get(spec["id"]), "note": data.get("error") or ("uses a beta branch" if data.get("beta") else None),
                         "stuck": bool(state == "old" and started and started > newest["at"] + SETTLE_SECONDS)})
        builds = {row["build"] for row in rows if row["build"]}
        return {"newest": newest, "rows": rows, "error": error, "differs": len(builds) > 1}

    def check(self, *, refresh=False):
        """Look at the game and the mods, and remember which running maps would update by a restart."""
        game, mods = self.view(refresh=refresh), self.mods.view(refresh=refresh)
        reasons = {}
        for row in game["rows"]:
            if row["state"] == "old" and row["running"] and row["auto"] is not False:
                reasons.setdefault(row["map"], []).append(f"game {game['newest']['build']}")
        for row in mods["rows"]:
            for alias in row["outdated"]:
                reasons.setdefault(alias, []).append(f"mod {row['id']} {row['updated']}")
        self.reasons, self.checked = reasons, self.ctl.wall()
        return game, mods

    def signature(self, name):
        return f"{self.ctl.sid(name)}:{';'.join(sorted(self.reasons[name]))}"

    def due(self, names, *, done=False):
        """Maps for the scheduled action update: running maps with something new. Each set of updates
        leads to one restart, so a map that does not update is not restarted every night."""
        found = [name for name in names if self.reasons.get(name) and not self.ctl.journal.known("update_restart", self.signature(name))]
        if done:
            for name in found:
                self.ctl.journal.first_time("update_restart", self.signature(name))
        return found

    def waiting(self, alias):
        """True when the last check found something and the map has not started since."""
        started = self.mods.started(alias)
        return bool(self.reasons.get(alias) and started and started < self.checked)

    # --- Checking in the background ---

    def wanted(self):
        config = self.ctl.config
        planned = schedule_settings(config)
        return (game_check_enabled(config) or mod_check_enabled(config)
                or planned["enabled"] and any(item["action"] == "update" and item.get("enabled", True) for item in planned["schedules"]))

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-updates", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()

    def loop(self):
        delay = FIRST_WATCH_SECONDS
        while not self.stop_event.wait(delay):
            delay = WATCH_SECONDS
            try:
                self.watch()
            except Exception as exc:
                self.ctl.say(f"Updates of the game and mods not checked ({type(exc).__name__}); trying again later.")

    def watch(self):
        if not self.wanted():
            return
        game, mods = self.check(refresh=True)
        old = [row["map"] for row in game["rows"] if row["state"] == "old" and row["running"]]
        if game_check_enabled(self.ctl.config) and old and self.ctl.journal.first_time("game", str(game["newest"]["build"])):
            self.ctl.say(f"A new version of the ARK server is available; old version on {', '.join(old)}.")
            self.ctl.emit("game_update_available", maps=old)
        if mod_check_enabled(self.ctl.config):
            self.mods.tell(mods)

    def show(self):
        view = self.view(refresh=True)
        if view["error"]:
            self.ctl.say(view["error"] + ".")
        for row in view["rows"]:
            text = {"old": "old version", "current": "newest version", "unknown": "unknown"}[row["state"]]
            self.ctl.say(f"{row['map']}: build {row['build'] or '?'}, {text}" + (f" ({row['note']})" if row["note"] else "")
                         + ("; does not update at a start, see AUTO_UPDATE under Startup" if row["state"] == "old" and row["auto"] is False else
                            "; still old after the last start" if row["stuck"] else ""))
