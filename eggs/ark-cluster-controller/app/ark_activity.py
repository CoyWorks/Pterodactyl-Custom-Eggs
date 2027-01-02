# SPDX-License-Identifier: GPL-3.0-only
"""Who played where, and a hint for players who are about to start a second survivor.

Remembering players is off by default, because names, IDs and play times are personal data. The
source is the player list that the health monitor already asks for. Survivors are found by the names
of their files; the files themselves are never read.
"""
import re
import threading

from ark_backups import world_folder
from ark_maintenance import player_settings
from ark_player_list import parse_online

GAP_SECONDS = 180  # three missed counts end a visit
KEEP_SECONDS = 90 * 86400
HINT_PAUSE = 86400
PROFILE = re.compile(r"(\d{17,19})\.arkprofile")
MESSAGE = "You already have a survivor on {map}. To play here with it, join {map} and travel through an obelisk. A new survivor here starts from zero."


NAMES = {"island": "The Island", "theisland": "The Island", "center": "The Center", "thecenter": "The Center", "scorchedearth": "Scorched Earth",
         "crystalisles": "Crystal Isles", "lostisland": "Lost Island"}


def title(alias):
    """The name of a map for people. The same as in app/web/app.js."""
    if alias in NAMES:
        return NAMES[alias]
    return re.sub(r"[^A-Za-z0-9 ]", " ", alias).strip().title() or "another map"


class Activity:
    def __init__(self, ctl, monitor):
        self.ctl, self.journal = ctl, ctl.journal
        self.lock = threading.Lock()
        self.hinted = {}  # (player, server ID) -> time
        monitor.on_players = self.observe

    def observe(self, alias, reply):
        """Runs in the health thread with a fresh answer to ListPlayers."""
        settings = player_settings(self.ctl.config)
        if not settings["track"] or alias not in self.ctl.servers:
            return
        sid, now = self.ctl.sid(alias), self.ctl.wall()
        for number, name in parse_online(reply):
            if self.journal.visit(number, name, sid, GAP_SECONDS) and settings["join_hint"]:
                try:
                    self.hint(alias, sid, number, now)
                except Exception as exc:
                    self.ctl.say(f"{alias}: join hint not sent ({type(exc).__name__}).")
        self.journal.forget_visits(now - KEEP_SECONDS)

    def profiles(self, alias):
        """{player ID: time of the file} for every survivor on this map."""
        items = self.ctl.api.list_files(self.ctl.sid(alias), world_folder(self.ctl.servers[alias]))["data"]
        found = {}
        for item in items:
            match = PROFILE.fullmatch(str(item["attributes"].get("name", "")))
            if match:
                found[match[1]] = item["attributes"].get("modified_at")
        return found

    def hint(self, alias, sid, number, now):
        """Only when the player has a survivor elsewhere and none here."""
        if now - self.hinted.get((number, sid), -HINT_PAUSE) < HINT_PAUSE or not self.ctl.enabled:
            return
        self.hinted[number, sid] = now
        if number in self.profiles(alias):
            return
        for other, spec in self.ctl.servers.items():
            if other != alias and spec.get("enabled", True) and number in self.profiles(other):
                self.ctl.rcon.chat_to(alias, self.ctl.servers[alias], number, MESSAGE.format(map=title(other)))
                self.ctl.emit("join_hint_sent", map=alias)
                return

    def survivors(self):
        """Every survivor per player, read on request."""
        names = {row["player"]: row["name"] for row in self.journal.visits()}
        found, unread = {}, []
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            try:
                for number, at in self.profiles(alias).items():
                    found.setdefault(number, []).append({"map": alias, "at": at})
            except Exception:
                unread.append(alias)
        return {"unread": unread, "players": [{"id": number, "name": names.get(number, ""), "maps": sorted(maps, key=lambda item: item["at"] or "", reverse=True)}
                                              for number, maps in sorted(found.items(), key=lambda item: (-len(item[1]), item[0]))]}

    def view(self):
        """Last visit and total time per player."""
        aliases = {spec["id"]: alias for alias, spec in self.ctl.servers.items()}
        players, now = {}, self.ctl.wall()
        for row in self.journal.visits():  # newest first
            if row["server"] not in aliases:
                continue
            item = players.setdefault(row["player"], {"id": row["player"], "name": row["name"], "map": aliases[row["server"]], "last": row["last"],
                                                      "online": now - row["last"] < GAP_SECONDS, "seconds": 0})
            item["seconds"] += row["seconds"]
        settings = player_settings(self.ctl.config)
        return {"track": settings["track"], "hint": settings["join_hint"], "seen": list(players.values())}

    def forget(self):
        self.journal.forget_visits(None)
