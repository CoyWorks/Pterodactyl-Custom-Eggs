# SPDX-License-Identifier: GPL-3.0-only
"""Change single ARK game settings. A file is only written while its map is offline.

Order of every write: copy the original next to it, check the copy, record the plan, write, read
back. If the result is not exactly as planned, the original is put back. When even that cannot be
confirmed, the map is not started, because ARK would replace a damaged file with defaults.
"""
import hashlib
import math
import re
import threading

from ark_settings import FILES, FOLDER, KNOWN_NAMES, MAX_BYTES, SECRET, SHOWN_SECTIONS, USER, canonical, failure, read_mode
from ark_settings_catalog import CATALOG, REPEATED

# Changing these here would cut the connection between the controller, the panel and the map.
CONNECTION = {"rconenabled", "rconport", "port", "queryport", "multihome"}
TEXTS = {"sessionname": 100, "message": 500}
COPY = ".before-controller"
MAX_NUMBER = 1_000_000_000
SAFE_NAME = re.compile(r"[A-Za-z0-9_]{1,80}(?:\[\d{1,3}\])?")
NUMBER = re.compile(r"-?\d{1,10}(?:\.\d{1,9})?")


class NotApplied(RuntimeError):
    """The file still has its original contents."""


class Rejected(NotApplied):
    """This change cannot work with the current file; trying again does not help."""


class Uncertain(RuntimeError):
    """The contents of the file are unknown; the map must not start."""


def extra(name):
    """FILE|SECTION|NAME of a setting outside the catalog, or None."""
    file, bar, rest = name.partition("|")
    section, second, key = rest.rpartition("|")
    if not (bar and second and file in FILES and section.strip() and key.strip()) or len(name) > 300 or not name.isprintable():
        return None
    return {"file": file, "section": section, "name": key, "kind": "extra"}


def value_kind(values):
    """What an existing setting outside the catalog holds: bool, number or None (leave it to the file)."""
    values = [value.strip().strip('"') for value in values]
    if values and all(value.lower() in ("true", "false") for value in values):
        return "bool"
    return "float" if values and all(NUMBER.fullmatch(value) for value in values) else None


def reference(row):
    """(name for a change, kind) of a row on the Settings page; (None, kind) when it cannot be changed here."""
    if (row["file"], row["section"].lower(), row["name"].lower()) in CATALOG:
        return row["name"] if editable(row["name"]) else None, row["kind"]
    cells = [cell for cell in row["cells"].values() if cell["source"] != "unset"]
    kind = value_kind([cell["value"] or "" for cell in cells]) if all(cell["source"] == "file" for cell in cells) else None
    name = f"{row['file']}|{row['section']}|{row['name']}"
    return name if kind and editable(name) else None, kind


def editable(name):
    item = extra(name)
    if item:
        key = item["name"].lower()
        misplaced = key in KNOWN_NAMES and (item["file"], item["section"].lower()) in SHOWN_SECTIONS
        return not (misplaced or key in CONNECTION or key in REPEATED or SECRET.search(key))
    name = name.lower()
    if name not in KNOWN_NAMES or name in CONNECTION or SECRET.search(name):
        return False
    return entry_of(name)["kind"] != "text" or name in TEXTS


def entry_of(name):
    item = extra(name)
    if item:
        return item
    file, section = KNOWN_NAMES[name.lower()][0]
    return CATALOG[file, section, name.lower()]


def clean_value(name, value):
    """Validated text for the file; None removes the line, so that ARK uses its default."""
    if not isinstance(name, str) or not editable(name):
        raise ValueError("This setting cannot be changed here")
    entry = entry_of(name)
    if value is None:
        if entry["kind"] == "extra":
            raise ValueError("The default of this setting is unknown; remove the line in the file itself")
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid value")
    value = value.strip()
    if entry["kind"] == "extra":
        kind = value_kind([value])
        if not kind or kind == "float" and abs(float(value)) > MAX_NUMBER:
            raise ValueError("Use True, False or a number")
        return value.capitalize() if kind == "bool" else value
    if entry["kind"] == "bool":
        if value.lower() not in ("true", "false"):
            raise ValueError("Use True or False")
        return value.capitalize()
    if entry["kind"] == "text":
        if not value or len(value) > TEXTS[name.lower()] or not value.isprintable() or '"' in value:
            raise ValueError(f"Use 1 to {TEXTS[name.lower()]} ordinary characters on one line, without quotation marks")
        return value
    if not re.fullmatch(r"\d{1,10}" if entry["kind"] == "int" else r"\d{1,10}(?:\.\d{1,6})?", value):
        raise ValueError("Use a whole number of 0 or more" if entry["kind"] == "int" else "Use a number of 0 or more, with at most 6 decimals")
    number = float(value)
    if not math.isfinite(number) or number > MAX_NUMBER:
        raise ValueError("This number is too large")
    return str(int(value)) if entry["kind"] == "int" else f"{number:.6f}".rstrip("0").rstrip(".")


def same_value(name, first, second):
    """Whether two values mean the same for ARK; None is ARK's default."""
    entry = entry_of(name)
    kind = None if entry["kind"] == "extra" else entry["kind"]
    first, second = (entry.get("default") if value is None else value for value in (first, second))
    return first is second or first is not None and second is not None and canonical(first, kind) == canonical(second, kind)


def several(names):
    """What to call a group of changes in one event."""
    names = {entry_of(name)["name"] for name in names}
    return names.pop() if len(names) == 1 else f"{len(names)} settings"


def open_text(raw):
    """(text, encoder) so that an unchanged text gives exactly the same bytes."""
    for mark, encoding in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8"), (b"", "utf-8"), (b"", "latin-1")):
        if raw.startswith(mark):
            try:
                text = raw[len(mark):].decode(encoding)
            except UnicodeDecodeError:
                continue
            if mark + text.encode(encoding) == raw:
                return text, lambda new, mark=mark, encoding=encoding: mark + new.encode(encoding)
    raise Rejected("the file has an unknown text format")


def edit(text, section, name, value):
    """Change one line and leave everything else as it is. Returns (text, old line, new line)."""
    lines = re.findall(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z", text)
    ending = "\r\n" if "\r\n" in text else "\n"
    current, found, end = None, [], None
    for number, line in enumerate(lines):
        bare = line.strip().strip("\ufeff\0")
        if bare.startswith("[") and bare.endswith("]"):
            current = bare[1:-1].strip().lower()
            if current == section.lower() and end is None:
                end = number + 1
        elif current == section.lower() and bare:
            if end is not None and all(x.strip() for x in lines[end:number]):
                end = number + 1  # directly after the last line of the first block
            if not bare.startswith((";", "#", "//")) and bare.partition("=")[0].strip().lower() == name.lower() and "=" in bare:
                found.append(number)
    if len(found) > 1:
        raise Rejected(f"{name} occurs {len(found)} times in the file; remove the extra lines first")
    if found:
        line = lines[found[0]]
        body, tail = line.rstrip("\r\n"), line[len(line.rstrip("\r\n")):]
        old = body.strip()
        if value is None:
            del lines[found[0]]
            return "".join(lines), old, None
        head = body[:body.index("=") + 1]
        quoted = re.fullmatch(r'\s*".*"\s*', body[len(head):])
        body = head + (f'"{value}"' if quoted else value)
        lines[found[0]] = body + tail
        return "".join(lines), old, body.strip()
    if value is None:
        return text, None, None
    new = f"{name}={value}"
    if end is None:
        if lines and not lines[-1].endswith(("\r", "\n")):
            lines[-1] += ending
        lines += ([ending] if lines else []) + [f"[{section}]{ending}", new + ending]
    else:
        if not lines[end - 1].endswith(("\r", "\n")):
            lines[end - 1] += ending
        lines.insert(end, new + ending)
    return "".join(lines), None, new


def change(text, name, value):
    """edit() for one setting. Outside the catalog only an existing line of the same kind is changed."""
    entry = entry_of(name)
    updated, old, new = edit(text, entry["section"], entry["name"], value)
    if entry["kind"] == "extra":
        if old is None:
            raise Rejected("this setting is not in the file of this map; add it there first")
        kind = value_kind([old.partition("=")[2]])
        if kind != value_kind([value]):
            raise Rejected("this setting uses " + {"bool": "True or False", "float": "a number"}.get(kind, "a value that can only be changed in the file"))
    return updated, old, new


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class SettingsEditor:
    def __init__(self, ctl, reader):
        self.ctl, self.reader, self.journal = ctl, reader, ctl.journal
        ctl.before_start = self.before_start
        self.refuse = lambda alias, name, value, now=False: None  # set by the player list

    # --- Files in the panel ---

    def fetch(self, sid, file):
        return self.ctl.api.file_contents(sid, f"{FOLDER}/{file}", max_bytes=MAX_BYTES)

    def present(self, sid):
        return {item["attributes"]["name"] for item in self.ctl.api.list_files(sid, FOLDER)["data"]}

    def original(self, sid, file, names):
        if file in names:
            return self.fetch(sid, file)
        if file == USER:
            raise NotApplied(f"{USER} was not found; start the map once so that ARK creates it")
        return b""  # Game.ini is optional

    @staticmethod
    def planned(raw, changes):
        """New contents after all changes, and the changes that do not fit this file."""
        text, encode = open_text(raw)
        rejected, previous = {}, {}
        for item in changes:
            try:
                updated, old, _ = change(text, item["name"], item["value"])
                encode(updated)
            except UnicodeEncodeError:
                rejected[item["id"]] = "the file cannot contain these characters"
            except Rejected as exc:
                rejected[item["id"]] = str(exc)
            else:
                text, previous[item["id"]] = updated, old.partition("=")[2].strip().strip('"') if old else None
        return encode(text), rejected, previous

    # --- Preparing a change ---

    def writable(self):
        return [name for name, spec in self.ctl.config["servers"].items() if spec.get("enabled", True) and read_mode(spec) == "write"]

    def check_maps(self, maps):
        allowed = self.writable()
        if not isinstance(maps, list) or not maps or len(set(map(str, maps))) != len(maps) or any(item not in allowed for item in maps):
            raise ValueError("Select maps for which changing settings is turned on")

    def preview_many(self, values, maps):
        """What a set of values would change per map. Reads the files, writes nothing."""
        self.check_maps(maps)
        try:
            overrides = {item["identifier"]: item.get("overrides", {}) for item in self.ctl.api.servers()}
        except Exception:
            raise ValueError("The panel did not answer; try again") from None
        rows = []
        for alias in maps:
            sid = self.ctl.sid(alias)
            row = {"map": alias, "when": None, "error": None, "changes": [], "skipped": [], "same": 0}
            rows.append(row)
            try:
                present, texts = self.present(sid), {}
                for name, value in values.items():
                    entry = entry_of(name)
                    file = entry["file"]
                    if file not in texts:
                        texts[file] = open_text(self.original(sid, file, present))
                    text, encode = texts[file]
                    try:
                        value = clean_value(name, value)
                        reason = self.refuse(alias, entry["name"], value)
                        if reason:
                            raise Rejected(reason)
                        given = overrides.get(sid, {}) if entry["kind"] != "extra" else {}
                        if entry["name"].lower() in given:
                            if same_value(name, given[entry["name"].lower()], value):
                                row["same"] += 1
                                continue
                            raise Rejected("this setting is in the start command, which overrides the file; change it under Startup in the panel")
                        updated, before, after = change(text, name, value)
                        encode(updated)
                    except UnicodeEncodeError:
                        row["skipped"].append({"name": entry["name"], "reason": "the file cannot contain these characters"})
                    except (Rejected, ValueError) as exc:
                        row["skipped"].append({"name": entry["name"], "reason": str(exc)})
                    else:
                        old = before.partition("=")[2].strip().strip('"') if before else None
                        if updated == text or len(values) > 1 and same_value(name, old, value):
                            row["same"] += 1
                            continue
                        texts[file] = updated, encode
                        row["changes"].append({"name": entry["name"], "ref": name, "value": value, "before": before, "after": after})
                row["when"] = "now" if self.ctl.state(alias) == "offline" else "start"
            except NotApplied as exc:
                row.update(error=str(exc), changes=[])
            except Exception as exc:
                row.update(error=failure(exc), changes=[])
        return rows

    def preview(self, name, value, maps):
        """What one new value would change per map."""
        value = clean_value(name, value)
        entry = entry_of(name)
        rows = []
        for row in self.preview_many({name: value}, maps):
            item = row["changes"][0] if row["changes"] else {"before": None, "after": None}
            error = row["error"] or (row["skipped"][0]["reason"] if row["skipped"] else "already has this value" if row["same"] else None)
            rows.append({"map": row["map"], "file": entry["file"], "before": item["before"], "after": item["after"], "when": row["when"], "error": error})
        return {"name": name if entry["kind"] == "extra" else entry["name"], "value": value, "maps": rows}

    @staticmethod
    def ready(rows):
        """The part of a preview that can be recorded: [(map, {name: value})]"""
        return [(row["map"], {item["ref"]: item["value"] for item in row["changes"]}) for row in rows if row["changes"] and not row["error"]]

    def queue(self, name, value, maps, source):
        return self.queue_many([(alias, {name: value}) for alias in maps], source)

    def queue_many(self, items, source):
        """Record the changes; maps that are offline are handled immediately in the background."""
        items = [(alias, {name: clean_value(name, value) for name, value in values.items()}) for alias, values in items]
        if not self.ctl.enabled or self.ctl.reserved():
            raise ValueError("Controller is read-only or maintenance or an update is pending")
        maps = [alias for alias, _ in items]
        self.check_maps(maps)
        created = self.ctl.wall()  # one time for what belongs together
        for alias, values in items:
            for name, value in values.items():
                if self.journal.add_change(self.ctl.sid(alias), name if extra(name) else entry_of(name)["name"], value, created) is None:
                    raise ValueError("The change could not be recorded; see the console")
        self.ctl.emit("setting_queued", maps=maps, setting=several([name for _, values in items for name in values]), source=source)
        thread = threading.Thread(target=self.apply_offline, args=(maps,), name="ark-settings", daemon=True)
        thread.start()
        return thread

    def undo_values(self, ids):
        """(map, values) that put back what a group of applied changes replaced."""
        if not isinstance(ids, list) or not ids or any(type(number) is not int for number in ids):
            raise ValueError("Invalid request")
        found = [item for item in self.changes() if item["id"] in ids and item["status"] == "applied"]
        if len(found) != len(set(ids)) or len({item["map"] for item in found}) != 1:
            raise ValueError("These changes cannot be undone together")
        return found[0]["map"], {item["ref"]: item["previous"] for item in found}

    def cancel(self, number):
        if type(number) is not int or not self.journal.cancel_change(number):
            raise ValueError("This change is not waiting any more")

    def changes(self):
        names = {spec["id"]: alias for alias, spec in self.ctl.config["servers"].items()}
        return [{**{key: item[key] for key in ("id", "value", "previous", "status", "reason", "created", "finished")},
                 "name": entry_of(item["name"])["name"], "ref": item["name"], "map": names[item["server"]]}
                for item in self.journal.recent_changes() if item["server"] in names]

    # --- Applying ---

    def apply_offline(self, maps):
        for alias in maps:
            with self.ctl.lock:  # no start, stop or restart at the same time
                try:
                    if self.ctl.enabled and not self.ctl.reserved() and alias in self.ctl.servers and self.ctl.state(alias) == "offline":
                        self.apply(alias)
                except Uncertain:
                    pass  # reported by apply; the next start is refused
                except Exception as exc:
                    self.ctl.say(f"{alias}: waiting settings not handled ({type(exc).__name__}); trying again at the next start.")

    def before_start(self, alias):
        """Called with an offline map, directly before its start signal."""
        self.apply(alias)

    def apply(self, alias):
        sid = self.ctl.sid(alias)
        waiting = self.journal.waiting_changes(sid)
        if not waiting:
            return
        if read_mode(self.ctl.servers[alias]) != "write":
            if any(item["status"] == "writing" for item in waiting):
                self.uncertain(alias, waiting[0], "an earlier change was interrupted and changing settings is now off")
            self.ctl.say(f"{alias}: {len(waiting)} setting(s) are waiting, but changing settings is off for this map.")
            return
        for file in sorted({entry_of(item["name"])["file"] for item in waiting}):
            changes = [item for item in waiting if entry_of(item["name"])["file"] == file]
            try:
                self.apply_file(alias, sid, file, changes)
            except Uncertain as exc:
                self.uncertain(alias, changes[0], str(exc), file)
            except Exception as exc:
                # Whatever went wrong: an unconfirmed write must never lead to a start.
                ids = {item["id"] for item in changes}
                if self.journal.failed or any(item["id"] in ids and item["status"] == "writing" for item in self.journal.waiting_changes(sid)):
                    self.uncertain(alias, changes[0], "a change to the settings file is not confirmed", file)
                reason = str(exc) if isinstance(exc, NotApplied) else failure(exc, writing=True)
                self.ctl.say(f"{alias}: settings not changed: {reason}. The file is unchanged and the change stays waiting.")
                self.ctl.emit("setting_failed", map=alias, setting=entry_of(changes[0]["name"])["name"], reason=reason)
        with self.reader.lock:
            self.reader.cached = None

    def uncertain(self, alias, item, reason, file=USER):
        self.ctl.say(f"{alias}: NOT STARTED: {reason}. Check {FOLDER}/{file} under Files; the copy from before the change is {file}{COPY}. "
                     f"When the file is right, type settings accept {alias} and start the map.")
        self.ctl.emit("setting_uncertain", map=alias, setting=entry_of(item["name"])["name"], reason="contents of the settings file are not confirmed")
        raise Uncertain(reason)

    def apply_file(self, alias, sid, file, changes):
        names = self.present(sid)
        interrupted = next((item for item in changes if item["status"] == "writing"), None)
        if interrupted:
            raw = self.recover(sid, file, names, changes, interrupted)
            if raw is None:
                return self.done(alias, [item for item in changes if item["status"] == "writing"], {})
            changes = [{**item, "status": "waiting"} for item in changes]
        else:
            raw = self.original(sid, file, names)
        refused = {}
        for item in changes:
            try:
                reason = self.refuse(alias, entry_of(item["name"])["name"], item["value"], now=True)
            except Rejected as exc:
                reason = str(exc)
            if reason:
                refused[item["id"]] = reason
        new, rejected, previous = self.planned(raw, [item for item in changes if item["id"] not in refused])
        rejected.update(refused)
        for item in changes:
            if item["id"] in rejected:
                self.journal.finish_change(item["id"], "failed", reason=rejected[item["id"]])
                self.ctl.say(f"{alias}: {entry_of(item['name'])['name']} not changed: {rejected[item['id']]}.")
                self.ctl.emit("setting_failed", map=alias, setting=entry_of(item["name"])["name"], reason=rejected[item["id"]])
        changes = [item for item in changes if item["id"] not in rejected]
        if not changes:
            return None
        if new != raw:
            copy = f"{FOLDER}/{file}{COPY}"
            self.ctl.api.write_file(sid, copy, raw)
            if self.fetch(sid, file + COPY) != raw:
                raise NotApplied("the copy of the original file could not be confirmed")
            if self.ctl.state(alias) != "offline":
                raise NotApplied("the map is not offline any more")
            if (self.fetch(sid, file) if file in names else b"") != raw:
                raise NotApplied("the file was changed by someone else at the same moment")
            if not self.journal.start_changes([item["id"] for item in changes], digest(raw), digest(new)):
                raise NotApplied("a change was cancelled at the same moment, or the operation journal is unavailable")
            self.write_checked(sid, file, raw, new, [item["id"] for item in changes])
        return self.done(alias, changes, previous)

    def write_checked(self, sid, file, raw, new, ids):
        try:
            self.ctl.api.write_file(sid, f"{FOLDER}/{file}", new)
        except Exception:
            pass  # an error does not prove that nothing was written: look at the file
        try:
            found = self.fetch(sid, file)
        except Exception:
            found = None
        if found == new:
            return
        if found != raw:
            try:
                self.ctl.api.write_file(sid, f"{FOLDER}/{file}", raw)
                found = self.fetch(sid, file)
            except Exception:
                found = None
        if found != raw:
            raise Uncertain("the settings file could not be confirmed after writing")
        self.journal.reset_changes(ids)
        raise NotApplied("the panel did not store the new file; the original is in place")

    def recover(self, sid, file, names, changes, interrupted):
        """After a controller crash during a write. Returns the contents to continue with, or None when it had succeeded."""
        found = self.original(sid, file, names)
        if digest(found) == interrupted["after_hash"]:
            return None
        if digest(found) != interrupted["before_hash"]:
            kept = self.fetch(sid, file + COPY) if file + COPY in names else None
            if kept is None or digest(kept) != interrupted["before_hash"]:
                raise Uncertain("an earlier change was interrupted and the copy of the original is not usable")
            target = self.planned(kept, [item for item in changes if item["status"] == "writing"])[0]
            if not target.startswith(found) and not kept.startswith(found):
                raise Uncertain("an earlier change was interrupted and the file was changed afterwards")
            # A cut-off write: put the original back before continuing.
            self.ctl.api.write_file(sid, f"{FOLDER}/{file}", kept)
            found = self.fetch(sid, file)
            if found != kept:
                raise Uncertain("an earlier change was interrupted and the original could not be put back")
        self.journal.reset_changes([item["id"] for item in changes if item["status"] == "writing"])
        return found

    def done(self, alias, changes, previous):
        for item in changes:
            self.journal.finish_change(item["id"], "applied", previous=previous.get(item["id"]))
            shown = "ARK's default" if item["value"] is None else item["value"]
            self.ctl.say(f"{alias}: {entry_of(item['name'])['name']} is now {shown}.")
        if changes:
            self.ctl.emit("setting_applied", map=alias, setting=several([item["name"] for item in changes]))

    def accept(self, alias):
        """The operator checked the file after an uncertain write."""
        rows = [item for item in self.journal.waiting_changes(self.ctl.sid(alias)) if item["status"] == "writing"]
        if not rows:
            raise ValueError("Nothing to accept for this map")
        for item in rows:
            self.journal.finish_change(item["id"], "failed", reason="checked by the operator after an interrupted write")
        self.ctl.say(f"{alias}: the current file is accepted. The interrupted change is closed; make it again if needed.")

    # --- Console ---

    def find(self, name):
        """A short name of an existing setting outside the catalog becomes its full reference."""
        if editable(name) or name.lower() in KNOWN_NAMES or SECRET.search(name):
            return name
        found = [ref for row in self.reader.read()["rows"] if row["name"].lower() == name.lower() for ref in [reference(row)[0]] if ref]
        if len(found) > 1:
            raise ValueError("This name is in more than one section; use one of: " + ", ".join(found))
        return found[0] if found else name

    def command(self, parts):
        """settings set|changes|cancel|accept; returns False for other options."""
        if parts[:1] == ["set"] and len(parts) >= 4:
            target, name, value = parts[1], self.find(parts[2]), " ".join(parts[3:])
            maps = self.writable() if target == "all" else [target]
            plan = self.preview(name, None if value.lower() == "default" else value, maps)
            ready = [row["map"] for row in plan["maps"] if not row["error"]]
            for row in plan["maps"]:
                self.ctl.say(f"{row['map']}: " + (f"not changed: {row['error']}" if row["error"] else
                                                  f"{row['before'] or '(not in the file)'} → {row['after'] or '(line removed)'}"
                                                  + (" now" if row["when"] == "now" else " at the next start by the controller")))
            if ready:
                self.queue(name, plan["value"], ready, "console")
        elif parts == ["changes"]:
            rows = self.changes()
            for item in reversed(rows):
                self.ctl.say(f"{item['id']} | {item['map']} | {item['name']}={'default' if item['value'] is None else item['value']} | {item['status']}"
                             + (f" | {item['reason']}" if item["reason"] else ""))
            if not rows:
                self.ctl.say("No changes yet.")
        elif parts[:1] == ["cancel"] and len(parts) == 2 and parts[1].isdigit():
            self.cancel(int(parts[1]))
            self.ctl.say("Change cancelled.")
        elif parts[:1] == ["accept"] and len(parts) == 2 and parts[1] in self.ctl.servers:
            self.accept(parts[1])
        else:
            return False
        return True
