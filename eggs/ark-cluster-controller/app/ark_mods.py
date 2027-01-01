# SPDX-License-Identifier: GPL-3.0-only
"""Which Steam Workshop mods each map uses, whether that differs, and which were updated.

Reads only: the list comes from the settings of the map or its start command, names and update times
come from the public Steam Web API without a key. Nothing is downloaded or installed.
"""
import datetime as dt
import json
import re
import threading
import urllib.parse
import urllib.request

from ark_integrations import USER_AGENT, RejectRedirect

STEAM = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
ARK_APP = 346110
MAX_MODS, MAX_BYTES = 100, 4 * 1024 * 1024
CACHE_SECONDS = 3600
FOLDER = "ShooterGame/Content/Mods"


def mod_check_enabled(config):
    value = config.get("mod_check", False)
    if type(value) is not bool:
        raise ValueError("mod_check must be a boolean")
    return value


def mod_ids(text):
    return list(dict.fromkeys(re.findall(r"\d{3,12}", text or "")))[:MAX_MODS]


def startup_mods(command):
    """(IDs, hidden) of ?GameModIds= in a start command. Hidden: given by a variable that this account may not read."""
    found = re.search(r"[?]GameModIds=([^\s?\"'&;]*)", command, re.IGNORECASE)
    if found and re.search(r"[$\[{]", found[1]):
        return [], True
    return mod_ids(found[1]) if found else [], False


def fetch_details(ids, *, opener=None):
    """{ID: {"title", "updated", "gone"}} from Steam."""
    form = {"itemcount": len(ids), **{f"publishedfileids[{number}]": item for number, item in enumerate(ids)}}
    request = urllib.request.Request(STEAM, data=urllib.parse.urlencode(form).encode(), headers={"User-Agent": USER_AGENT})
    with (opener or urllib.request.build_opener(RejectRedirect())).open(request, timeout=20) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Steam's answer is too large")
    found = {}
    for item in json.loads(raw)["response"]["publishedfiledetails"]:
        number, title, updated = str(item.get("publishedfileid")), item.get("title"), item.get("time_updated")
        good = item.get("result") == 1 and type(updated) is int and item.get("consumer_app_id") == ARK_APP
        name = " ".join("".join(char for char in str(title) if char.isprintable()).split())[:80] if good else None
        found[number] = {"title": name or None, "updated": updated if good else None, "gone": not good}
    return {number: found.get(number, {"title": None, "updated": None, "gone": True}) for number in ids}


class Mods:
    def __init__(self, ctl, reader, monitor, *, fetch=fetch_details):
        self.ctl, self.reader, self.monitor, self.fetch = ctl, reader, monitor, fetch
        self.lock = threading.Lock()
        self.cached = None  # (time, IDs, details)
        self.problem = None

    def lists(self, *, refresh=False):
        """{map: {"mods": [IDs], "source"}}; a list in the start command wins over the file."""
        result = self.reader.read(refresh=refresh)
        row = next((row for row in result["rows"] if row["name"] == "ActiveMods"), None)
        try:
            given, self.problem = {item["identifier"]: item for item in self.ctl.api.servers()}, None
        except Exception:
            given, self.problem = {}, "Start commands could not be read; mods given there are missing"
        found = {}
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            cell = row["cells"].get(alias) if row else None
            item = given.get(spec["id"], {})
            if item.get("mods_hidden"):
                found[alias] = {"mods": None, "source": "start"}
            elif item.get("mods"):
                found[alias] = {"mods": item["mods"], "source": "start"}
            elif alias in result["maps"]:
                found[alias] = {"mods": mod_ids(cell["value"]) if cell and cell["source"] in ("file", "start") else [], "source": "file"}
            else:
                found[alias] = {"mods": None, "source": None}  # not readable
        return found

    def details(self, ids, *, refresh=False):
        with self.lock:
            now = self.ctl.clock()
            if self.cached and self.cached[1] == ids and now - self.cached[0] < (60 if refresh else CACHE_SECONDS):
                return self.cached[2]
            found = self.fetch(ids) if ids else {}
            self.cached = (now, ids, found)
            return found

    def files(self, alias):
        """{ID: time} of the mods that are installed on a map, or None when that cannot be read."""
        try:
            entries = [item["attributes"] for item in self.ctl.api.list_files(self.ctl.sid(alias), FOLDER)["data"]]
            return {item["name"].removesuffix(".mod"): dt.datetime.fromisoformat(item["modified_at"]).timestamp()
                    for item in entries if re.fullmatch(r"\d{3,12}\.mod", item["name"])}
        except Exception:
            return None

    def started(self, alias):
        """Time when a running map started, or None."""
        with self.monitor.lock:
            record = self.monitor.records.get(alias)
            uptime = record["metrics"].get("uptime") if record and record["panel_state"] == "running" else None
            age = self.ctl.clock() - record["sample_time"] if record else 0
        return self.ctl.wall() - age - uptime / 1000 if uptime else None

    def view(self, *, refresh=False):
        lists = self.lists(refresh=refresh)
        ids = list(dict.fromkeys(number for item in lists.values() for number in item["mods"] or ()))[:MAX_MODS]
        try:
            details, error = self.details(ids, refresh=refresh), None
        except Exception as exc:
            details, error = {}, f"Steam did not answer ({type(exc).__name__}); names and updates are missing"
        starts = {alias: self.started(alias) for alias in lists}
        readable = [alias for alias, item in lists.items() if item["mods"] is not None]
        files = {alias: self.files(alias) for alias in readable if lists[alias]["mods"]}

        def old(alias, number, updated):
            """A running map still has the version from before the last update on Steam."""
            if not updated or not starts[alias]:
                return False
            return updated > (files[alias][number] if files[alias] and number in files[alias] else starts[alias])
        rows = []
        for number in ids:
            info = details.get(number, {})
            used = [alias for alias in readable if number in lists[alias]["mods"]]
            rows.append({"id": number, "title": info.get("title"), "updated": info.get("updated"), "gone": info.get("gone", False), "maps": used,
                         "missing": [alias for alias in readable if alias not in used],
                         "outdated": [alias for alias in used if old(alias, number, info.get("updated"))],
                         "absent": [alias for alias in used if files[alias] is not None and number not in files[alias]]})
        orders = {tuple(number for number in lists[alias]["mods"]) for alias in readable}
        same = len({frozenset(order) for order in orders}) <= 1
        return {"rows": rows, "lists": lists, "maps": list(lists), "unread": [alias for alias in lists if alias not in readable and not lists[alias]["source"]],
                "hidden": [alias for alias in lists if alias not in readable and lists[alias]["source"]], "error": self.problem or error,
                "order_differs": same and len(orders) > 1}

    def tell(self, view):
        """One event per update that a running map does not have yet."""
        for row in view["rows"]:
            if row["outdated"] and self.ctl.journal.first_time("mod", f"{row['id']}:{row['updated']}"):
                self.ctl.say(f"Mod {row['title'] or row['id']} was updated on Steam; old version on {', '.join(row['outdated'])}.")
                self.ctl.emit("mod_updated", maps=row["outdated"], reason=f"mod {row['id']}")

    def show(self):
        view = self.view(refresh=True)
        if view["error"]:
            self.ctl.say(view["error"] + ".")
        for row in view["rows"]:
            notes = ([f"not on {', '.join(row['missing'])}"] if row["missing"] else []) + (["not found on Steam"] if row["gone"] else []) + (
                [f"old version on {', '.join(row['outdated'])}"] if row["outdated"] else []) + ([f"not installed on {', '.join(row['absent'])}"] if row["absent"] else [])
            self.ctl.say(f"{row['id']} {row['title'] or ''}: {', '.join(row['maps'])}" + (f" | {'; '.join(notes)}" if notes else ""))
        if not view["rows"] and not view["hidden"] and not view["unread"]:
            self.ctl.say("No mods found.")
        if view["order_differs"]:
            self.ctl.say("All maps have the same mods, but not in the same order.")
        for alias in view["hidden"]:
            self.ctl.say(f"{alias}: the mods are in a Startup variable; give the API account Startup > Read on this map.")
        for alias in view["unread"]:
            self.ctl.say(f"{alias}: mods unknown; use map edit {alias} game_settings=read.")
