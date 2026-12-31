# SPDX-License-Identifier: GPL-3.0-only
"""Named sets of game settings. A profile only changes the settings it contains.

Nothing follows a profile by itself: applying one is an ordinary change with a preview, and
changing a profile does not touch any map. Values are checked with the same rules as single
changes, so passwords, connection settings, texts and lists cannot get into a profile.
"""
import json
import re
import threading

from ark_settings_edit import clean_value, editable, entry_of, reference, same_value

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}")
MAX_PROFILES, MAX_SETTINGS, MAX_BYTES = 30, 300, 1024 * 1024
UNSURE = ("start", "conflict", "hidden")


def allowed(ref):
    """Texts such as the server name belong to one map."""
    return isinstance(ref, str) and editable(ref) and entry_of(ref)["kind"] != "text"


class Profiles:
    def __init__(self, ctl, reader, editor, path, atomic_write):
        self.ctl, self.reader, self.editor, self.path, self.atomic_write = ctl, reader, editor, path, atomic_write
        self.lock = threading.Lock()

    def load(self):
        """{name: {setting: value or None for ARK's default}}"""
        try:
            with open(self.path, "rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise ValueError(f"config/{self.path.name} cannot be read ({type(exc).__name__})") from None
        try:
            data = json.loads(raw)
            if len(raw) > MAX_BYTES or data["version"] != 1:
                raise ValueError
            profiles = {}
            for name, values in data["profiles"].items():
                if not NAME.fullmatch(name) or not values or not all(allowed(ref) for ref in values):
                    raise ValueError
                profiles[name] = {ref: clean_value(ref, value) for ref, value in values.items()}
            return profiles
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
            # Never overwrite a file that somebody edited by hand.
            raise ValueError(f"config/{self.path.name} is not valid; correct it or delete it") from None

    def store(self, profiles):
        try:
            self.atomic_write(self.path, (json.dumps({"version": 1, "profiles": profiles}, indent=2, sort_keys=True) + "\n").encode())
        except OSError as exc:
            raise ValueError(f"The profile could not be stored ({type(exc).__name__})") from None

    def candidates(self, alias, *, refresh=False):
        """Settings of this map that a new profile can contain: set on any map, or used by another profile."""
        result = self.reader.read(refresh=refresh)
        if alias not in result["maps"]:
            raise ValueError("The settings of this map cannot be read")
        used = {ref.lower() for values in self.load().values() for ref in values}
        found = []
        for row in result["rows"]:
            ref, _ = reference(row)
            cell = row["cells"][alias]
            if not allowed(ref) or cell["source"] in UNSURE:
                continue
            if ref.lower() not in used and not any(other["source"] == "file" for other in row["cells"].values()):
                continue
            try:
                value = clean_value(ref, cell["value"] if cell["source"] == "file" else None)
            except ValueError:
                continue  # an unusual value, or a mod setting that this map does not have
            found.append({"ref": ref, "label": row["label"], "category": row["category"], "value": value, "default": row["default"]})
        return found

    def save(self, name, alias, refs=None):
        """Create or replace a profile from the current values of one map."""
        if not isinstance(name, str) or not NAME.fullmatch(name := " ".join(name.split())):
            raise ValueError("Use a name of 1 to 40 letters, digits, spaces, - or _")
        values = {item["ref"]: item["value"] for item in self.candidates(alias, refresh=True)}
        if refs is not None:
            if not isinstance(refs, list) or any(ref not in values for ref in refs):
                raise ValueError("The settings changed in the meantime; choose them again")
            values = {ref: values[ref] for ref in refs}
        if not values or len(values) > MAX_SETTINGS:
            raise ValueError(f"Choose 1 to {MAX_SETTINGS} settings")
        with self.lock:
            profiles = self.load()
            # The same name in other capitals would be confusing.
            replaced = [known for known in profiles if known.lower() == name.lower()]
            for known in replaced:
                del profiles[known]
            if len(profiles) >= MAX_PROFILES:
                raise ValueError(f"There are already {MAX_PROFILES} profiles; delete one first")
            profiles[name] = values
            self.store(profiles)
        self.ctl.say(f"Settings profile {name} {'replaced' if replaced else 'saved'}: {len(values)} setting(s) from {alias}. No map was changed.")
        return len(values)

    def delete(self, name):
        with self.lock:
            profiles = self.load()
            if name not in profiles:
                raise ValueError("Unknown profile")
            del profiles[name]
            self.store(profiles)
        self.ctl.say(f"Settings profile {name} deleted. No map was changed.")

    def values(self, name):
        profiles = self.load()
        if not isinstance(name, str) or name not in profiles:
            raise ValueError("Unknown profile")
        return profiles[name]

    def view(self):
        """Every profile with its settings, and per map how many of them have another value."""
        result = self.reader.read()
        rows = {ref.lower(): row for row in result["rows"] for ref in [reference(row)[0]] if ref}
        shown = []
        for name, values in sorted(self.load().items(), key=lambda item: item[0].lower()):
            differs = dict.fromkeys(result["maps"], 0)
            for ref, value in values.items():
                row = rows.get(ref.lower())
                for alias in differs:
                    cell = row["cells"][alias] if row else None
                    # A setting that is on no map at all has ARK's default everywhere.
                    current = cell["value"] if cell and cell["source"] in ("file", "start") else None
                    if cell and cell["source"] in ("conflict", "hidden") or not same_value(ref, current, value):
                        differs[alias] += 1
            shown.append({"name": name, "differs": differs, "settings": [
                {"ref": ref, "label": rows[ref.lower()]["label"] if ref.lower() in rows else entry_of(ref)["name"], "value": value}
                for ref, value in values.items()]})
        return shown

    def command(self, parts):
        """profiles | profiles show|save|apply|delete"""
        if not parts:
            rows = self.view()
            for item in rows:
                states = [f"{alias}: " + (f"{count} differ" if count else "same") for alias, count in item["differs"].items()]
                self.ctl.say(f"{item['name']}: {len(item['settings'])} setting(s)" + (f" | {', '.join(states)}" if states else ""))
            if not rows:
                self.ctl.say("No profiles yet. Use profiles save MAP NAME.")
        elif parts[0] == "show" and len(parts) > 1:
            for ref, value in self.values(" ".join(parts[1:])).items():
                self.ctl.say(f"{entry_of(ref)['name']}={'default' if value is None else value}")
        elif parts[0] == "save" and len(parts) > 2:
            self.save(" ".join(parts[2:]), parts[1])
        elif parts[0] == "delete" and len(parts) > 1:
            self.delete(" ".join(parts[1:]))
        elif parts[0] == "apply" and len(parts) > 2:
            plan = self.editor.preview_many(self.values(" ".join(parts[2:])), self.editor.writable() if parts[1] == "all" else [parts[1]])
            for row in plan:
                if row["error"]:
                    self.ctl.say(f"{row['map']}: not changed: {row['error']}")
                    continue
                for item in row["changes"]:
                    self.ctl.say(f"{row['map']}: {item['before'] or '(not in the file)'} → {item['after'] or '(line removed)'}")
                for item in row["skipped"]:
                    self.ctl.say(f"{row['map']}: {item['name']} skipped: {item['reason']}")
                self.ctl.say(f"{row['map']}: {len(row['changes'])} change(s)" + (" now" if row["when"] == "now" else " at the next start by the controller")
                             if row["changes"] else f"{row['map']}: nothing to change")
            items = self.editor.ready(plan)
            if items:
                self.editor.queue_many(items, "console")
        else:
            raise ValueError("Use profiles, profiles show NAME, profiles save MAP NAME, profiles apply MAP|all NAME or profiles delete NAME")
