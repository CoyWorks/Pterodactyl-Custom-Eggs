# SPDX-License-Identifier: GPL-3.0-only
"""One list of mods for all maps, written to the Startup variable of each map.

The map downloads and removes mods itself while it starts; nothing changes on a running map.
Removing a mod makes ARK delete its structures, items and dinos, so a backup comes first.
"""
import re

from ark_integrations import backup_settings
from ark_mods import mod_ids

LIMIT = 100
LINK = re.compile(r"(?:https?://)?(?:www\.)?steamcommunity\.com/(?:sharedfiles|workshop)/filedetails/\?(?:[^\s#]*&)?id=(\d{3,12})(?:[&#].*)?")
VARIABLE = re.compile(r"[?]GameModIds=(?:\$\{([A-Za-z0-9_]{1,60})\}|\{\{([A-Za-z0-9_]{1,60})\}\})(?=[\s?\"'&;]|$)", re.IGNORECASE)


def list_settings(config):
    """Entries in load order: {"id", "maps"}; maps is "all" or a list of names. None when there is no list yet."""
    entries = config.get("mod_list")
    if entries is None:
        return None
    if not isinstance(entries, list) or len(entries) > LIMIT:
        raise ValueError(f"mod_list must be a list of at most {LIMIT} mods")
    for entry in entries:
        maps = entry.get("maps") if isinstance(entry, dict) and set(entry) == {"id", "maps"} else None
        if not maps or not isinstance(entry["id"], str) or not re.fullmatch(r"\d{3,12}", entry["id"]) or maps != "all" and (
                not isinstance(maps, list) or any(name not in config["servers"] for name in maps) or len(set(maps)) != len(maps)):
            raise ValueError("Every mod in mod_list needs an id and maps (all, or names of maps)")
    if len({entry["id"] for entry in entries}) != len(entries):
        raise ValueError("mod_list names a mod twice")
    return entries


def wanted(entries, alias):
    return [entry["id"] for entry in entries if entry["maps"] == "all" or alias in entry["maps"]]


def combined(lists, everywhere):
    """A list that describes what the maps have now, keeping their order as far as possible."""
    order = []
    for mods in lists.values():
        place = 0
        for number in mods:
            if number in order:
                place = order.index(number) + 1
            else:
                order.insert(place, number)
                place += 1
    return [{"id": number, "maps": "all" if everywhere and len(have) == len(lists) else have}
            for number in order for have in [[alias for alias, mods in lists.items() if number in mods]]]


def mod_number(text):
    """The number in a Workshop link, or a bare number."""
    text = text.strip() if isinstance(text, str) else ""
    link = LINK.fullmatch(text)
    if not link and not re.fullmatch(r"\d{3,12}", text):
        raise ValueError("Use the number of a mod, or its address on the Steam Workshop")
    return link[1] if link else text


class ModList:
    def __init__(self, ctl, store, mods):
        self.ctl, self.store, self.mods = ctl, store, mods

    def maps(self):
        return [alias for alias, spec in self.ctl.servers.items() if spec.get("enabled", True)]

    def view(self, lists):
        """For the page; lists is the answer of Mods.lists()."""
        known = {alias: item["mods"] for alias, item in lists.items() if item["mods"] is not None}
        saved = list_settings(self.ctl.config)
        changes = self.ctl.journal.mod_changes()
        rows = []
        for alias in lists:
            last = next((item for item in changes if item["server"] == self.ctl.sid(alias)), None)
            started = self.mods.started(alias)
            rows.append({"map": alias, "differs": saved is not None and alias in known and known[alias] != wanted(saved, alias),
                         "restart": bool(last and started and last["at"] > started), "changed": last["at"] if last else None,
                         "undo": bool(last and last["before"] != last["after"])})
        return {"entries": saved if saved is not None else combined(known, len(known) == len(lists)), "saved": saved is not None, "maps": rows,
                "backup": self.backs_up()}

    def backs_up(self):
        backup = backup_settings(self.ctl.config)
        return backup["enabled"] and backup["method"] == "panel"

    def variable(self, alias):
        """(name, mods) of the variable with the mods of a map; raises ValueError with what to do."""
        try:
            command, variables = self.ctl.api.startup(self.ctl.sid(alias))
        except Exception as exc:
            raise ValueError("needs Startup > Read for the API account" if "HTTP 403" in str(exc) else "Startup could not be read") from None
        found = VARIABLE.search(command)
        if not found:
            raise ValueError("the mods are not in a Startup variable; change ActiveMods in GameUserSettings.ini by hand")
        name = found[1] or found[2]
        if name not in variables:
            raise ValueError(f"the variable {name} is hidden in the panel")
        value, editable = variables[name]
        if not editable:
            raise ValueError(f"the variable {name} is read-only in the panel")
        return name, mod_ids(value)

    def check(self, entries):
        """Refuse a list with unknown mods; returns their names."""
        config = {"servers": self.ctl.servers, "mod_list": entries}
        list_settings(config)
        if entries is None:
            raise ValueError("Invalid list")
        ids = [entry["id"] for entry in entries]
        try:
            details = self.mods.fetch(ids) if ids else {}
        except Exception:
            raise ValueError("Steam did not answer, so the mods could not be checked; try again") from None
        return details

    def find(self, text):
        number = mod_number(text)
        info = self.check([{"id": number, "maps": "all"}])[number]
        if info["gone"]:
            raise ValueError("Steam does not know this as a public mod for ARK: Survival Evolved")
        return {"id": number, "title": info["title"]}

    def preview(self, entries):
        details = self.check(entries)
        rows = []
        for alias in self.maps():
            after, row = wanted(entries, alias), {"map": alias, "error": None, "added": [], "removed": [], "order": False}
            try:
                row["before"] = before = self.variable(alias)[1]
            except ValueError as exc:
                rows.append({**row, "error": str(exc), "before": None, "after": after})
                continue
            row.update(after=after, added=[x for x in after if x not in before], removed=[x for x in before if x not in after])
            row["order"] = [x for x in before if x in after] != [x for x in after if x in before]
            lost = [x for x in row["added"] if details.get(x, {}).get("gone")]
            if lost:
                row["error"] = f"{', '.join(lost)}: not found on Steam, so it cannot be downloaded"
            rows.append(row)
        names = {number: info["title"] for number, info in details.items() if info["title"]}
        return {"maps": rows, "names": names, "backup": self.backs_up()}

    def undo(self, alias):
        """The list with this map as it was before its last change."""
        last = next((item for item in self.ctl.journal.mod_changes() if alias in self.ctl.servers and item["server"] == self.ctl.sid(alias)), None)
        if not last:
            raise ValueError("There is no earlier list for this map")
        lists = {name: item["mods"] for name, item in self.mods.lists().items() if item["mods"] is not None}
        saved = list_settings(self.ctl.config)
        if saved is not None:
            lists = {name: wanted(saved, name) for name in self.maps()}
        entries = combined({alias: last["before"], **{name: mods for name, mods in lists.items() if name != alias}}, set(lists) == set(self.maps()))
        return entries

    def apply(self, entries, rows, source="web"):
        """Save the list, then write each map from the preview. True when every map succeeded."""
        todo = [row for row in rows if row["before"] is not None and row["before"] != row["after"] and not row["error"]]
        with self.ctl.lock:
            if not self.ctl.enabled or self.ctl.reserved():
                raise ValueError("Controller is read-only or maintenance or an update is pending")
            self.store.change(lambda config: config.update(mod_list=entries))
            done = [self.write(row, source) for row in todo]
            if any(done) and not all(done):
                maps = [row["map"] for row, good in zip(todo, done) if not good]
                self.ctl.say(f"WARNING: the mods now differ between maps; {', '.join(maps)} did not get the new list. Players who travel with items or dinos of a missing mod can lose them.")
                self.ctl.emit("mods_partly_changed", maps=maps, source=source, reason="some maps did not get the new list")
        return all(done)

    def write(self, row, source):
        alias = row["map"]

        def refuse(reason):
            self.ctl.say(f"{alias}: mods not changed: {reason}.")
            self.ctl.emit("mods_change_failed", map=alias, source=source, reason=reason)
            return False
        if row["removed"] and self.backs_up() and not self.ctl.run("backup", [alias], source=source):
            return refuse("the backup before removing a mod failed")
        try:
            name, before = self.variable(alias)
            if before != row["before"]:
                return refuse("the list was changed in the panel meanwhile; look at the preview again")
            self.ctl.api.set_variable(self.ctl.sid(alias), name, ",".join(row["after"]))
            written = self.variable(alias)[1] == row["after"]
        except ValueError as exc:
            return refuse(str(exc))
        except Exception as exc:
            return refuse("needs Startup > Update for the API account" if "HTTP 403" in str(exc) else "the panel refused the change or did not answer")
        if not written:
            return refuse("the panel shows another value after the change")
        self.ctl.journal.mod_changed(self.ctl.sid(alias), before, row["after"])
        parts = [f"added {', '.join(row['added'])}"] * bool(row["added"]) + [f"removed {', '.join(row['removed'])}"] * bool(row["removed"])
        self.ctl.say(f"{alias}: mods saved ({'; '.join(parts) or 'order changed'}). They are used after the next start of the map.")
        self.ctl.emit("mods_changed", map=alias, source=source, reason="; ".join(parts) or "order changed")
        return True
