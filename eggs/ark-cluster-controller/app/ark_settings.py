# SPDX-License-Identifier: GPL-3.0-only
"""Read ARK game settings from the panel and compare them between maps. Never writes.

Passwords and web addresses are replaced while the file is read. Nothing is written to disk.
"""
import re
import threading

from ark_settings_catalog import CATALOG, GAME, REPEATED, STATS, STAT_BASES, USER

FOLDER = "ShooterGame/Saved/Config/LinuxServer"
FILES = (USER, GAME)
MAX_BYTES = 2 * 1024 * 1024
CACHE_SECONDS = 300
MIN_REFRESH_SECONDS = 10
HIDDEN = "(hidden)"
SECRET = re.compile(r"password|passwd|token|secret|webhook|api_?key|private|credential|auth|url|uri|license", re.IGNORECASE)
# A secret inside another value, such as ?password=x, or a web address.
INLINE = re.compile(r"(?:password|passwd|token|secret|webhook|api_?key)\s*[=:]\s*[^\s,)]|://", re.IGNORECASE)
PLAIN = re.compile(r"true|false|[+-]?\d{0,9}(?:\.\d{1,9})?f?", re.IGNORECASE)
SHOWN_SECTIONS = {(file, section) for file, section, _ in CATALOG}
KNOWN_NAMES = {}
for _file, _section, _name in CATALOG:
    KNOWN_NAMES.setdefault(_name, []).append((_file, _section))
SCALARS = {name for name in KNOWN_NAMES if not SECRET.search(name)}


def read_mode(spec):
    """Per map: off (default), read or write."""
    mode = spec.get("game_settings", "off")
    if mode not in ("off", "read", "write"):
        raise ValueError("game_settings must be off, read or write")
    return mode


def decode(raw):
    """ARK writes UTF-16 when a file contains special characters."""
    for mark, encoding in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"), (b"\xef\xbb\xbf", "utf-8-sig")):
        if raw.startswith(mark):
            return raw.decode(encoding)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def parse(text):
    """[(section, name, value)] in file order, and the number of lines that are not a setting."""
    entries, strange, section = [], 0, ""
    for line in text.splitlines():
        line = line.strip().strip("\ufeff\0")
        if not line or line[0] in ";#" or line.startswith("//"):
            continue
        if line[0] == "[" and line[-1] == "]":
            section = line[1:-1].strip()
            continue
        name, sign, value = line.partition("=")
        name = name.strip()
        if not sign or not name or not section:
            strange += 1
            continue
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] == '"':
            value = value[1:-1]
        entries.append((section, name.lstrip("+"), value))
    return entries, strange


def protected(file, section, name, value):
    """Hide passwords everywhere. In other sections show only on/off, ordinary numbers and ARK's own lists."""
    return bool(SECRET.search(name)) or ((file, section.lower()) not in SHOWN_SECTIONS and name.lower() not in REPEATED
                                         and not PLAIN.fullmatch(value))


def internal(file, section):
    """Engine and client preferences that say nothing about the game rules."""
    section = section.lower()
    return (file, section) not in SHOWN_SECTIONS and (section.startswith("/script/") or section == "scalabilitygroups")


def startup_variable(item, name):
    """The value of one variable under Startup, or None when this account cannot see it."""
    for variable in ((item.get("relationships") or {}).get("variables") or {}).get("data") or []:
        variable = variable["attributes"]
        if variable.get("env_variable") == name:
            value = variable.get("server_value")
            return str((variable.get("default_value") if value is None else value) or "")
    return None


def expand_startup(item, *, spaces=False):
    """The start command with the values of its variables, for a server from the panel.

    The panel fills in {{NAME}} but not ${NAME}. Values are only sent with the Startup > Read permission.
    Variables with a secret name stay as they are. So do values with spaces or quotes, unless asked for.
    """
    values = {}
    for variable in ((item.get("relationships") or {}).get("variables") or {}).get("data") or []:
        variable = variable["attributes"]
        name, value = str(variable.get("env_variable")), variable.get("server_value")
        value = re.sub(r"\s*,\s*", ",", str((variable.get("default_value") if value is None else value) or "")).strip()
        if not SECRET.search(name) and (spaces or not re.search(r"[\s?\"'&;$`\\]", value)):
            values[name] = value
    command = item.get("invocation")
    return re.sub(r"\$\{(\w+)\}|\{\{(\w+)\}\}|\$(\w+)", lambda found: values.get(found[1] or found[2] or found[3], found[0]),
                  command if isinstance(command, str) else "")


def startup_overrides(command):
    """Known game settings given as ?Name=Value in a start command. The command itself is not kept."""
    found = {}
    for name, value in re.findall(r"\?([A-Za-z]+)=([^\s?\"'&;]+)", command if isinstance(command, str) else ""):
        if name.lower() in SCALARS and not any(mark in value for mark in ("[", "{", "$")):
            found[name.lower()] = value[:60]
    return found


def exclusive_join(command):
    return bool(re.search(r"(?:^|\s)-exclusivejoin(?=\s|$|[\"'])", command if isinstance(command, str) else "", re.IGNORECASE))


def canonical(value, kind):
    """Values that mean the same compare as equal: 1, 1.0 and 1.000000."""
    text = value.strip().lower()
    if kind == "bool":
        return {"true": True, "1": True, "false": False, "0": False}.get(text, text)
    if kind in ("int", "float") or kind is None:
        try:
            return round(float(text), 5) if re.fullmatch(r"[+-]?\d*\.?\d+(?:e[+-]?\d+)?f?", text) else text
        except (ValueError, OverflowError):
            return text
    return value.strip()


def well_formed(value, kind):
    if kind == "bool":
        return value.strip().lower() in ("true", "false", "1", "0")
    if kind in ("int", "float"):
        return isinstance(canonical(value, kind), float)
    return True


class MapSettings:
    """Settings of one map. Only comparable, already protected values are kept."""

    def __init__(self, texts, overrides=None):
        self.values, self.names, self.warnings = {}, {}, []
        self.missing = [file for file in FILES if texts.get(file) is None]
        self.overrides = overrides or {}
        for file, text in texts.items():
            if text is None:
                continue
            entries, strange = parse(text)
            if strange:
                self.warnings.append(f"{file}: {strange} line(s) are not recognized as a setting")
            for section, name, value in entries:
                key = (file, section.lower(), name.lower())
                if internal(file, section):
                    continue
                if protected(file, section, name, value):
                    value = HIDDEN if value else ""  # only: set or empty
                elif INLINE.search(value):
                    value = HIDDEN
                self.values.setdefault(key, []).append(value)
                self.names.setdefault(key, (section, name))
        self.review()

    def review(self):
        for (file, section, name), values in sorted(self.values.items()):
            shown = self.names[file, section, name][1]
            entry = CATALOG.get((file, section, name))
            if entry and HIDDEN not in values:
                if len({canonical(value, entry["kind"]) for value in values}) > 1:
                    self.warnings.append(f"{shown} is set {len(values)} times with different values")
                if any(not well_formed(value, entry["kind"]) for value in values):
                    self.warnings.append(f"{shown} has a value that does not fit this setting")
            elif not entry and name in KNOWN_NAMES and (file, section) in SHOWN_SECTIONS:
                right_file, right_section = KNOWN_NAMES[name][0]
                self.warnings.append(f"{shown} is in {file} [{self.names[file, section, name][0]}], but belongs in "
                                     f"{right_file} [{CATALOG[right_file, right_section, name]['section']}]; ARK probably ignores it")

    def cell(self, key, entry):
        """What applies on this map: value and where it comes from."""
        name = key[2]
        if entry and name in self.overrides:
            return {"value": self.overrides[name], "source": "start"}
        if key[0] in self.missing and not entry:
            return {"value": None, "source": "unset"}
        values = self.values.get(key)
        if not values or values == [""] and (not entry or entry["kind"] != "text" or SECRET.search(name)):
            return {"value": entry["default"] if entry else None, "source": "default" if entry and entry["default"] is not None else "unset"}
        if HIDDEN in values:
            return {"value": f"{len(values)} line{'s' if len(values) > 1 else ''}" if name in REPEATED else None, "source": "hidden"}
        if len(values) > 1 and name in REPEATED:
            return {"value": f"{len(values)} lines", "source": "file", "compare": tuple(sorted(values))}
        if len(values) > 1 and len({canonical(value, entry and entry["kind"]) for value in values}) > 1:
            return {"value": " / ".join(values)[:120], "source": "conflict", "compare": tuple(values)}
        return {"value": values[0][:120] + ("…" if len(values[0]) > 120 else ""), "source": "file", "compare": values[0]}


def describe(key, maps):
    """Catalog entry, or a description for a setting outside the catalog."""
    if key in CATALOG:
        return CATALOG[key]
    section, name = next(item.names[key] for item in maps.values() if key in item.names)
    base, bracket, index = key[2].partition("[")
    if bracket and base in STAT_BASES and index[:-1].isdigit() and int(index[:-1]) < len(STATS):
        return {"file": key[0], "section": section, "name": name, "category": "Stats", "kind": "float", "default": None,
                "label": f"{STAT_BASES[base]}: {STATS[int(index[:-1])]}"}
    category = "Lists" if key[2] in REPEATED else "Not in the catalog" if key[:2] in SHOWN_SECTIONS else "Mods and other sections"
    return {"file": key[0], "section": section, "name": name, "category": category,
            "kind": None, "default": None}


def label(name):
    """TamingSpeedMultiplier → Taming speed multiplier"""
    text = re.sub(r"^b(?=[A-Z])", "", name)
    text = re.sub(r"P[vV]([EP])", r" PV\1 ", text).replace("SPlus", " S+ ")
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text).split()
    words = [{"PVE": "PvE", "PVP": "PvP", "Url": "URL"}.get(word, word if word.isupper() and len(word) > 1 else word.lower()) for word in words]
    return " ".join(words)[:1].upper() + " ".join(words)[1:]


def tidy(value, kind):
    """3.500000 → 3.5"""
    number = canonical(value, kind) if value is not None and kind != "bool" and kind != "text" else None
    return f"{number:.10g}" if isinstance(number, float) else value


def compare(maps):
    """One row per setting, grouped by category; settings outside the catalog come last."""
    extra = sorted({key for item in maps.values() for key in item.values if key not in CATALOG})
    rows = []
    for key in (*CATALOG, *extra):
        entry = describe(key, maps)
        cells, seen, changed = {}, set(), False
        for alias, item in maps.items():
            cell = item.cell(key, entry if key in CATALOG else None)
            raw = cell.pop("compare", cell["value"])
            same = canonical(raw, entry["kind"]) if isinstance(raw, str) else raw
            if cell["source"] in ("hidden", "unset"):
                same = cell["source"]
            seen.add(same)
            standard = entry["default"] is not None and same == canonical(entry["default"], entry["kind"])
            changed |= cell["source"] not in ("default", "unset") and not standard
            if cell["source"] in ("file", "start", "default"):
                cell["value"] = tidy(cell["value"], entry["kind"])
            cells[alias] = cell
        rows.append({"file": entry["file"], "section": entry["section"], "name": entry["name"], "category": entry["category"],
                     "label": entry.get("label") or label(entry["name"]) + (f" ({entry['section']})" if (entry["file"], entry["section"].lower()) not in SHOWN_SECTIONS else ""), "default": tidy(entry["default"], entry["kind"]), "cells": cells, "kind": entry["kind"],
                     "differs": len(seen) > 1, "changed": changed})
    order = list(dict.fromkeys(row["category"] for row in rows))
    return sorted(rows, key=lambda row: order.index(row["category"]))


class SettingsReader:
    """Reads on request only, because every read is an entry in the panel's activity log."""

    def __init__(self, ctl):
        self.ctl = ctl
        self.lock = threading.Lock()
        self.cached = None  # (time, result, roster)

    def selected(self):
        return {name: spec["id"] for name, spec in self.ctl.config["servers"].items()
                if spec.get("enabled", True) and read_mode(spec) != "off"}

    def read_map(self, sid):
        listing = self.ctl.api.list_files(sid, FOLDER)["data"]
        present = {item["attributes"]["name"] for item in listing if item["attributes"].get("is_file", True)}
        if USER not in present:
            raise RuntimeError(f"{USER} not found in {FOLDER}")
        return {file: decode(self.ctl.api.file_contents(sid, f"{FOLDER}/{file}", max_bytes=MAX_BYTES)) if file in present else None
                for file in FILES}

    def read(self, *, refresh=False):
        """{"at", "maps", "errors", "rows", "warnings"}; one failing map does not hide the others."""
        with self.lock:
            roster, now = self.selected(), self.ctl.clock()
            if self.cached and self.cached[2] == roster and now - self.cached[0] < (MIN_REFRESH_SECONDS if refresh else CACHE_SECONDS):
                return self.cached[1]
            maps, errors = {}, {}
            overrides = {}
            if roster:
                try:
                    overrides = {item["identifier"]: item.get("overrides", {}) for item in self.ctl.api.servers()}
                except Exception:
                    errors[""] = "start commands could not be read; settings given there are not shown"
            for alias, sid in roster.items():
                try:
                    maps[alias] = MapSettings(self.read_map(sid), overrides.get(sid))
                except Exception as exc:
                    errors[alias] = failure(exc)
            result = {"at": self.ctl.wall(), "maps": list(maps), "errors": errors, "rows": compare(maps) if maps else [],
                      "warnings": {alias: item.warnings for alias, item in maps.items() if item.warnings},
                      "missing": {alias: item.missing for alias, item in maps.items() if item.missing},
                      "unread": [name for name, spec in self.ctl.config["servers"].items() if spec.get("enabled", True) and name not in roster]}
            self.cached = (now, result, roster)
            return result

    def show(self, options):
        """Console: differences between maps, or what one map changes from the defaults."""
        names = list(self.ctl.config["servers"])
        if len(options) > 1 or options and options[0] not in names:
            raise ValueError("Use settings, settings MAP, settings set MAP|all NAME VALUE, settings changes, settings cancel ID or settings accept MAP")
        result, say = self.read(refresh=True), self.ctl.say
        if not result["maps"] and not result["errors"]:
            say("No map allows this yet. Use map edit NAME game_settings=read; see the guide Game settings for the permissions.")
            return
        for alias, text in result["errors"].items():
            say(f"[FAIL] {alias + ': ' if alias else ''}{text}")
        wanted = options or result["maps"]
        rows = [row for row in result["rows"] if (row["cells"].get(options[0], {}).get("source") in ("file", "start", "conflict", "hidden")
                                                  and row["changed"] if options else row["differs"])]
        for row in rows:
            cells = [f"{alias}={text_of(row['cells'][alias])}" for alias in wanted if alias in row["cells"]]
            say(f"{row['name']}: {', '.join(cells)}" + (f" (default {row['default']})" if row["default"] is not None else ""))
        if result["maps"]:
            say(f"{len(rows)} setting(s) " + (f"changed on {options[0]}." if options else "differ between the maps."))
        for alias, lines in result["warnings"].items():
            for line in lines if not options or alias == options[0] else []:
                say(f"[WARN] {alias}: {line}")


def text_of(cell):
    return {"hidden": "set, hidden", "unset": "not set"}.get(cell["source"]) or f"{cell['value']}" + {
        "default": " (default)", "start": " (start command)", "conflict": " (set more than once)"}.get(cell["source"], "")


def failure(exc, *, writing=False):
    text = str(exc)
    if "HTTP 403" in text:
        if writing:
            return "no permission to write; give the API account File: Create on this map"
        return "no permission; give the API account File: Read and Read content on this map"
    if "too large" in text:
        return "a settings file is larger than 2 MB and was not read"
    if "not found in" in text:
        return f"{USER} was not found; start the map once so that ARK creates it"
    if text.startswith("API "):
        return "the panel did not return the files; try again later"
    return f"settings could not be read ({type(exc).__name__})"
