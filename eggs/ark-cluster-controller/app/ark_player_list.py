# SPDX-License-Identifier: GPL-3.0-only
"""One list of allowed players for all maps, written to ARK's PlayersExclusiveJoinList.txt.

The controller has the main list and only writes in one direction. Reading players back from the
maps would bring somebody back who was removed. A file that somebody changed by hand is reported
and stays as it is until the operator chooses. Names and IDs never appear in events.
"""
import json
import re
import threading

from ark_settings import failure
from ark_settings_edit import COPY, Rejected

FOLDER, FILE = "ShooterGame/Binaries/Linux", "PlayersExclusiveJoinList.txt"
ID = re.compile(r"\d{17,19}")  # Steam 17 digits, Epic 19
ONLINE = re.compile(r"\s*\d+\.\s+(.+),\s*(\d{17,19})\s*")
MAX_BYTES, MAX_PLAYERS, CACHE_SECONDS = 256 * 1024, 1000, 300
SETTING = "useexclusivelist"


def parse(raw):
    """(IDs in order, number of lines that are no ID)"""
    lines = [line.strip() for line in raw.decode("utf-8-sig", "replace").replace("\0", "").splitlines() if line.strip()]
    ids = list(dict.fromkeys(line for line in lines if ID.fullmatch(line)))
    return ids, sum(not ID.fullmatch(line) for line in lines)


def parse_online(reply):
    """[(ID, name)] of the recognized lines in an answer to ListPlayers."""
    found = []
    for line in reply.decode("utf-8", "replace").splitlines() if isinstance(reply, bytes) else ():
        match = ONLINE.fullmatch(line)
        if match:
            found.append((match[2], " ".join("".join(char for char in match[1] if char.isprintable()).split())[:40]))
    return found


def clean(value, limit, label):
    text = " ".join(value.split()) if isinstance(value, str) else None
    if text is None or len(text) > limit or not text.isprintable():
        raise ValueError(f"{label} can be at most {limit} ordinary characters")
    return text


class PlayerList:
    def __init__(self, ctl, editor, path, atomic_write):
        self.ctl, self.editor, self.path, self.atomic_write = ctl, editor, path, atomic_write
        self.lock = threading.RLock()  # the stored list
        self.seen = {}  # server ID -> (time, IDs or None, other lines, error)
        self.reported = set()
        previous = ctl.before_start

        def before_start(alias):
            self.apply(alias)  # first the list, then the setting that may turn it on
            if previous:
                previous(alias)
        ctl.before_start = before_start
        editor.refuse = self.refuse

    # --- Stored list ---

    def load(self):
        """{"players": {id: {"name", "note"}}, "maps": {server ID: IDs that were last confirmed on that map}}"""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {"players": {}, "maps": {}}
        except OSError as exc:
            raise ValueError(f"config/{self.path.name} cannot be read ({type(exc).__name__})") from None
        try:
            data = json.loads(raw)
            if data["version"] != 1 or not all(ID.fullmatch(key) for key in data["players"]):
                raise ValueError
            players = {key: {"name": clean(item["name"], 40, "Name"), "note": clean(item["note"], 100, "Note")} for key, item in data["players"].items()}
            if not all(isinstance(sid, str) and isinstance(ids, list) and all(isinstance(x, str) for x in ids) for sid, ids in data["maps"].items()):
                raise ValueError
            return {"players": players, "maps": data["maps"]}
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
            raise ValueError(f"config/{self.path.name} is not valid; correct it or delete it") from None

    def store(self, data):
        try:
            self.atomic_write(self.path, (json.dumps({"version": 1, **data}, indent=2, ensure_ascii=False) + "\n").encode())
        except OSError as exc:
            raise ValueError(f"The list could not be stored ({type(exc).__name__})") from None

    def put(self, number, name="", note=""):
        """Add a player, or change the name and note."""
        number = number.strip() if isinstance(number, str) else ""
        if not ID.fullmatch(number):
            raise ValueError("Use the Steam ID (17 digits) or Epic ID (19 digits); a player finds it with whoami in the game console")
        item = {"name": clean(name, 40, "Name"), "note": clean(note, 100, "Note")}
        with self.lock:
            data = self.load()
            if number not in data["players"] and len(data["players"]) >= MAX_PLAYERS:
                raise ValueError(f"The list can have at most {MAX_PLAYERS} players")
            new = number not in data["players"]
            data["players"][number] = item
            self.store(data)
        return self.spread() if new else None

    def remove(self, number):
        with self.lock:
            data = self.load()
            if number not in data["players"]:
                raise ValueError("This player is not in the list")
            if len(data["players"]) == 1 and data["maps"]:
                raise ValueError("The last player cannot be removed while maps use this list; nobody could join any more")
            del data["players"][number]
            self.store(data)
        return self.spread()

    # --- Files on the maps ---

    def fetch(self, sid):
        names = {item["attributes"]["name"] for item in self.ctl.api.list_files(sid, FOLDER)["data"]}
        return self.ctl.api.file_contents(sid, f"{FOLDER}/{FILE}", max_bytes=MAX_BYTES) if FILE in names else None

    def look(self, sid, *, refresh=False):
        """(IDs or None, other lines, error)"""
        known, now = self.seen.get(sid), self.ctl.clock()
        if known and not refresh and now - known[0] < CACHE_SECONDS:
            return known[1:]
        try:
            ids, other = parse(self.fetch(sid) or b"")
            found = (ids, other, None)
        except Exception as exc:
            found = (None, 0, "the list of this map was not found or is too large" if "404" in str(exc) or "large" in str(exc) else
                     failure(exc))
        self.seen[sid] = (now, *found)
        return found

    def sync(self, alias, on):
        """Keep this map equal to the main list from now on; an existing file is taken over first."""
        if type(on) is not bool or alias not in self.ctl.servers:
            raise ValueError("Unknown map")
        sid = self.ctl.sid(alias)
        if not on:
            with self.lock:
                data = self.load()
                data["maps"].pop(sid, None)
                self.store(data)
            return None
        if alias not in self.editor.writable():
            raise ValueError("Changing files is not turned on for this map; use map edit NAME game_settings=write")
        return self.take(alias, sid, add=True)

    def resolve(self, alias, mode):
        """After a change by hand: add its players to the main list, or let the main list win."""
        if mode not in ("add", "overwrite") or alias not in self.ctl.servers:
            raise ValueError("Invalid request")
        sid = self.ctl.sid(alias)
        if sid not in self.load()["maps"]:
            raise ValueError("This map is not kept in sync")
        return self.take(alias, sid, add=mode == "add")

    def take(self, alias, sid, *, add):
        ids, _, error = self.look(sid, refresh=True)
        if error:
            raise ValueError(f"{alias}: {error}")
        with self.lock:
            data = self.load()
            if add:
                for number in ids:
                    data["players"].setdefault(number, {"name": "", "note": f"From {alias}"[:100]})
            if len(data["players"]) > MAX_PLAYERS:
                raise ValueError(f"The list can have at most {MAX_PLAYERS} players")
            if not data["players"]:
                raise ValueError("Add at least one player to the list first, such as yourself")
            data["maps"][sid] = ids
            self.store(data)
        return self.spread()

    def spread(self):
        """Maps that are offline get the list immediately, in the background."""
        thread = threading.Thread(target=self.apply_offline, name="ark-player-list", daemon=True)
        thread.start()
        return thread

    def apply_offline(self):
        for alias in list(self.ctl.servers):
            with self.ctl.lock:
                try:
                    if (self.ctl.enabled and not self.ctl.reserved() and alias in self.ctl.servers
                            and self.ctl.sid(alias) in self.load()["maps"] and self.ctl.state(alias) == "offline"):
                        self.apply(alias)
                except Exception as exc:
                    self.ctl.say(f"{alias}: player list not handled ({type(exc).__name__}); trying again at the next start.")

    def apply(self, alias):
        """Write the list to an offline map. Never raises: the old list is no reason to keep a map down."""
        try:
            sid = self.ctl.sid(alias)
            data = self.load()
            if sid not in data["maps"]:
                return
            if alias not in self.editor.writable():
                raise RuntimeError("changing files is off for this map")
            self.write(alias, sid, data)
        except Exception as exc:
            reason = str(exc) if type(exc) in (RuntimeError, ValueError) and not str(exc).startswith("API ") else failure(exc, writing=True)
            self.ctl.say(f"{alias}: player list not updated: {reason}. Trying again at the next start.")
            self.ctl.emit("player_list_failed", map=alias, reason=reason)

    def write(self, alias, sid, data):
        wanted = list(data["players"])
        raw = self.fetch(sid)
        ids, other = parse(raw or b"")
        self.seen[sid] = (self.ctl.clock(), ids, other, None)
        if set(ids) == set(wanted):
            return self.confirm(sid, ids)
        if not wanted:
            raise RuntimeError("the list is empty; nobody could join any more")
        if set(ids) != set(data["maps"][sid]):
            if sid not in self.reported:
                self.reported.add(sid)
                self.ctl.emit("player_list_conflict", map=alias, reason="changed by someone else")
            self.ctl.say(f"{alias}: {FILE} was changed by someone else and is left as it is. Choose on the Players page, or use whitelist resolve.")
            return None
        new = ("\n".join(wanted) + "\n").encode()
        if raw:
            self.ctl.api.write_file(sid, f"{FOLDER}/{FILE}{COPY}", raw)
        if self.ctl.state(alias) != "offline":
            raise RuntimeError("the map is not offline any more")
        try:
            self.ctl.api.write_file(sid, f"{FOLDER}/{FILE}", new)
        except Exception:
            pass  # an error does not prove that nothing was written: look at the file
        if self.fetch(sid) != new:
            # A half-written list could keep players out, so the old one goes back.
            self.ctl.api.write_file(sid, f"{FOLDER}/{FILE}", raw or b"")
            if (self.fetch(sid) or b"") != (raw or b""):
                raise RuntimeError(f"the new list could not be confirmed; the copy of the old one is {FILE}{COPY}")
            raise RuntimeError("the panel did not store the new list; the old one is in place")
        self.seen[sid] = (self.ctl.clock(), wanted, 0, None)
        self.confirm(sid, wanted)
        self.ctl.say(f"{alias}: player list updated, {len(wanted)} player(s).")
        self.ctl.emit("player_list_written", map=alias)
        return None

    def confirm(self, sid, ids):
        self.reported.discard(sid)
        with self.lock:
            data = self.load()
            if sid in data["maps"] and data["maps"][sid] != ids:
                data["maps"][sid] = ids
                self.store(data)

    def refuse(self, alias, name, value, *, now=False):
        """Reason why this setting must not be applied to this map, or None. Turning the list on must not lock everybody out."""
        if name.lower() != SETTING or value != "True":
            return None
        sid, data = self.ctl.sid(alias), self.load()
        if sid not in data["maps"]:
            return "first keep the player list of this map in sync on the Players page; otherwise nobody may be able to join"
        if now and not parse(self.fetch(sid) or b"")[0]:
            raise Rejected("the player list of this map is empty, so nobody could join")
        return None

    # --- Display ---

    def view(self, *, refresh=False):
        data, wanted, rows = self.load(), None, []
        wanted = set(data["players"])
        writable = self.editor.writable()
        result = self.editor.reader.read()
        setting = next((row for row in result["rows"] if row["name"].lower() == SETTING), None)
        try:
            flags = {item["identifier"]: item.get("exclusive", False) for item in self.ctl.api.servers()}
        except Exception:
            flags = {}
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            sid = spec["id"]
            cell = setting["cells"].get(alias) if setting else None
            row = {"map": alias, "sync": sid in data["maps"], "writable": alias in writable, "state": "off", "error": None, "extra": [], "missing": 0,
                   "exclusive": "start" if flags.get(sid) else "on" if cell and str(cell["value"]).lower() == "true" else "off" if cell else None}
            rows.append(row)
            if not row["sync"]:
                continue
            ids, other, row["error"] = self.look(sid, refresh=refresh)
            if row["error"]:
                row["state"] = "error"
            elif set(ids) == wanted:
                row["state"] = "same"
            elif set(ids) == set(data["maps"][sid]):
                row["state"] = "waiting"
            else:
                row.update(state="conflict", extra=[number for number in ids if number not in wanted], missing=len(wanted - set(ids)))
        return {"players": [{"id": number, **item} for number, item in data["players"].items()], "maps": rows}

    def online(self):
        """Players who are connected now. Asked for on request, never stored."""
        known, found, unread = set(self.load()["players"]), [], []
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            try:
                if self.ctl.state(alias) != "running":
                    continue
                reply = self.ctl.rcon.list_players(alias, spec, timeout=5).decode("utf-8", "replace")
            except Exception:
                unread.append(alias)
                continue
            for line in reply.splitlines():
                match = ONLINE.fullmatch(line)
                if not match:
                    # Not recognized is not the same as nobody online.
                    if line.strip() and line.strip().casefold() != "no players connected" and alias not in unread:
                        unread.append(alias)
                else:
                    name = "".join(char for char in match[1] if char.isprintable())
                    found.append({"map": alias, "name": " ".join(name.split())[:40], "id": match[2], "known": match[2] in known})
        return {"online": found, "unread": unread}

    def command(self, parts):
        """whitelist | whitelist add|remove|sync|resolve"""
        if not parts:
            view = self.view(refresh=True)
            for item in view["players"]:
                self.ctl.say(" | ".join(filter(None, (item["id"], item["name"], item["note"]))))
            if not view["players"]:
                self.ctl.say("The player list is empty. Use whitelist add ID NAME.")
            texts = {"off": "not in sync", "same": "up to date", "waiting": "changes at the next start", "conflict": "changed by someone else"}
            for row in view["maps"]:
                self.ctl.say(f"{row['map']}: {row['error'] or texts[row['state']]}; only listed players: "
                             + {"start": "on (start command)", "on": "on", "off": "off", None: "unknown"}[row["exclusive"]])
        elif parts[0] == "add" and len(parts) > 1:
            self.put(parts[1], " ".join(parts[2:]))
            self.ctl.say("Player saved.")
        elif parts[0] == "remove" and len(parts) == 2:
            self.remove(parts[1])
            self.ctl.say("Player removed. Running maps follow at their next start.")
        elif parts[0] == "sync" and len(parts) == 3 and parts[2] in ("on", "off"):
            self.sync(parts[1], parts[2] == "on")
            self.ctl.say(f"{parts[1]}: player list sync is {parts[2]}.")
        elif parts[0] == "resolve" and len(parts) == 3:
            self.resolve(parts[1], parts[2])
            self.ctl.say(f"{parts[1]}: done.")
        else:
            raise ValueError("Use whitelist, whitelist add ID NAME, whitelist remove ID, whitelist sync MAP on|off or whitelist resolve MAP add|overwrite")
