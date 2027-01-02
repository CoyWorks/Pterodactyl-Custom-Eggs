# SPDX-License-Identifier: GPL-3.0-only
"""Backups of ARK worlds made, checked, restored and cleaned up with Pterodactyl's own backups.

A backup holds only the world folder of one map: world, survivors and tribes. Settings, game files
and the shared CrossARK folder are not in it, so restoring one never changes those. A restore never
asks the panel to empty the server first, and always starts with a safety backup.
"""
import datetime as dt
import fnmatch
import hashlib
import pathlib
import re
import tarfile
import threading
import time
import urllib.parse
import urllib.request

from ark_integrations import USER_AGENT, backup_settings
from ark_save_verification import verification_settings

WORLDS = "ShooterGame/Saved/SavedArks"
PREFIX, SAFETY = "ARK world", "ARK before restore"
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_ARCHIVE = 64 * 1024 ** 3
RESTORE_SECONDS = 3600
DATED = "*_*.*.*_*.*.*.ark"  # copies that ARK makes itself
CLOCK_SECONDS = 60  # the clock of the node may differ this much from the one of the controller


class Broken(RuntimeError):
    """The archive was read and is not usable."""


def world_folder(spec):
    file = verification_settings(spec)["file"]
    return str(pathlib.PurePosixPath(file).parent) if file else WORLDS


def world_name(spec):
    """File name of the world that this map uses, when it is configured."""
    file = verification_settings(spec)["file"]
    return pathlib.PurePosixPath(file).name if file else None


def ignored_files(folder):
    """Everything except the files directly in the world folder, without ARK's own dated copies."""
    return "\n".join(("*", f"!/{folder}/*", f"/{folder}/*/*", DATED, "*.tmp", "*.bak", "*.tribebak", "*.profilebak"))


def when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() if text else None


def doomed(rows, retain, proven=()):
    """Backups that the retention rules no longer need, oldest first. rows are dicts of view()."""
    if not retain:
        return []
    own = sorted((row for row in rows if row["kind"] == "world" and row["status"] == "ready"), key=lambda row: row["created"], reverse=True)
    keep = {row["uuid"] for row in own[:max(1, retain["last"])]}
    for amount, form in ((retain["daily"], "%Y-%m-%d"), (retain["weekly"], "%G-%V")):
        periods = {}
        for row in own:  # newest first, so the first one of a period is kept
            periods.setdefault(dt.datetime.fromtimestamp(row["created"]).strftime(form), row["uuid"])
        keep |= set(list(periods.values())[:amount])
    # Never lose the newest one that was really read back.
    keep |= {next((row["uuid"] for row in own if row["uuid"] in proven), None)}
    return [row for row in reversed(own) if row["uuid"] not in keep and not row["locked"]]


class BackupMethod:
    """Uses the configured method for everything that asks for a backup."""

    def __init__(self, ctl, bridge, panel):
        self.ctl, self.bridge, self.panel = ctl, bridge, panel

    def __getattr__(self, name):
        return getattr(self.panel if backup_settings(self.ctl.config)["method"] == "panel" else self.bridge, name)


class PanelBackups:
    def __init__(self, ctl, *, clock=time.monotonic, sleep=time.sleep, opener=None):
        self.ctl, self.clock, self.sleep = ctl, clock, sleep
        self.open = opener or urllib.request.build_opener(NoRedirect()).open
        self.restoring = None  # map that is being restored
        self.asking = threading.Lock()
        self.after_backup = self.offsite = None  # set by the copies outside the node

    # --- Reading ---

    def rows(self, alias):
        """All backups of one map, newest first."""
        checks = self.ctl.journal.backup_checks()
        found = []
        for item in self.ctl.api.backups(self.ctl.sid(alias)):
            name = str(item.get("name", ""))
            ours = item.get("ignored_files") == ignored_files(world_folder(self.ctl.servers[alias])).split("\n")
            kind = "safety" if ours and name.startswith(SAFETY) else "world" if ours and name.startswith(PREFIX) else "other"
            done = item.get("completed_at") is not None
            found.append({"uuid": item["uuid"], "name": name[:100], "kind": kind, "created": when(item["created_at"]),
                          "status": "failed" if done and not item["is_successful"] else "ready" if done else "busy",
                          "bytes": item.get("bytes") or 0, "locked": bool(item.get("is_locked")), "checksum": item.get("checksum") or "",
                          "check": checks.get(item["uuid"])})
        return sorted(found, key=lambda row: row["created"], reverse=True)

    def find(self, alias, uuid):
        if alias not in self.ctl.servers or not isinstance(uuid, str) or not UUID.fullmatch(uuid):
            raise ValueError("Unknown backup")
        row = next((row for row in self.rows(alias) if row["uuid"] == uuid), None)
        if row is None:
            raise ValueError("Unknown backup")
        return row

    # --- Making ---

    def request(self, alias, sid, label, ignored):
        """One request at a time: the panel can fail when several backups start together.

        After a server error, ask once more, but only when the panel really has no new backup.
        """
        with self.asking:
            known = {row["uuid"] for row in self.rows(alias)}
            try:
                return self.ctl.api.create_backup(sid, label, ignored)
            except RuntimeError as exc:
                if "HTTP 5" not in str(exc):
                    raise
            self.sleep(5)
            made = [row["uuid"] for row in self.rows(alias) if row["uuid"] not in known and row["name"] == label]
            return made[0] if made else self.ctl.api.create_backup(sid, label, ignored)

    def make(self, alias, title, deadline):
        """Ask for a backup and wait until the panel says it is finished."""
        sid = self.ctl.sid(alias)
        folder = world_folder(self.ctl.servers[alias])
        label = f"{title} {dt.datetime.fromtimestamp(self.ctl.wall()).strftime('%Y-%m-%d %H:%M')}"
        try:
            uuid = self.request(alias, sid, label, ignored_files(folder))
        except RuntimeError as exc:
            hint = {"HTTP 400": "the backup limit of this server is reached or 0", "HTTP 403": "no permission; give the API account Backup > Create and Read",
                    "HTTP 429": "the panel allows two backups per ten minutes; try again later",
                    "HTTP 5": "the panel had an internal error twice; see storage/logs of the panel"}
            raise RuntimeError(next((text for code, text in hint.items() if code in str(exc)), str(exc))) from None
        while True:
            try:
                row = self.find(alias, uuid)
            except (RuntimeError, OSError):
                row = {"status": "busy"}  # a read that fails says nothing about the backup
            if row["status"] == "ready":
                return row
            if row["status"] == "failed":
                raise RuntimeError("the panel could not make the backup; see the Wings log on the node")
            if self.clock() >= deadline:
                raise RuntimeError("the panel did not finish the backup in time; it can still finish later")
            self.sleep(3)

    def snapshot(self, names, *, mode="independent", fresh_after=None, include_cluster=False):
        settings = backup_settings(self.ctl.config)
        deadline = self.clock() + settings["timeout_seconds"]

        def one(alias):
            row = self.make(alias, PREFIX, deadline)
            if not row["bytes"]:
                raise RuntimeError("the backup is empty")
            if settings["verify"]:
                self.newest_save(alias, self.ctl.servers[alias], self.check(alias, row), (fresh_after or {}).get(alias))
            self.ctl.say(f"{alias}: backup ready, {row['bytes'] / 1048576:.1f} MB{', checked' if settings['verify'] else ''}.")
            return row

        ok, results = self.ctl.parallel(one, names)
        done = [name for name in names if name in results]
        missed = [name for name in names if name not in results]
        if done:
            self.ctl.emit("backup_completed", maps=done, mode="panel")
        if missed:
            self.ctl.emit("backup_failed", maps=missed, mode="panel", reason="backup failed or unconfirmed")
        for alias in done if settings["verify"] else ():  # an unread backup is no reason to remove a good one
            self.prune(alias)
        if done and self.after_backup:
            self.after_backup()
        return ok

    def newest_save(self, alias, spec, facts, wanted):
        """Refuse a readable backup that misses the save that was just made."""
        if wanted is None:
            return
        name, worlds = world_name(spec), facts["worlds"]
        if name is None and len(worlds) > 1:
            self.ctl.say(f"{alias}: the backup has several worlds, so which one is in use is not checked; set save_verification.file.")
        stamp = worlds[name][1] if name else max(at for _, at in worlds.values())
        # Save verification read the time of this same file, so only the rounding to whole seconds can differ.
        same_clock = verification_settings(spec)["enabled"]
        late = int(wanted) - stamp
        if late > (1 if same_clock else CLOCK_SECONDS):
            raise RuntimeError(f"the backup is readable, but its world is {late} seconds older than the save that was just made" + (
                "" if same_clock else "; if that is not true, the clocks of the controller and the node differ"))

    def prune(self, alias):
        """Remove old backups, only directly after a new one succeeded."""
        retain = backup_settings(self.ctl.config)["retain"]
        try:
            rows = self.rows(alias)
            for row in doomed(rows, retain, {row["uuid"] for row in rows if row["check"] and row["check"]["ok"]}):
                self.ctl.api.delete_backup(self.ctl.sid(alias), row["uuid"])
                self.ctl.say(f"{alias}: old backup {row['name']} removed by the retention rules.")
        except Exception as exc:
            self.ctl.say(f"{alias}: old backups not cleaned up ({exc if type(exc) is RuntimeError else type(exc).__name__}); the new one is safe.")

    # --- Checking ---

    def check(self, alias, row):
        """Download the archive, compare the checksum and read every file in it. Raises when it is not usable."""
        folder = world_folder(self.ctl.servers[alias])
        try:
            url = self.ctl.api.backup_url(self.ctl.sid(alias), row["uuid"])
        except RuntimeError as exc:
            raise RuntimeError("the backup could not be checked: no permission; give the API account Backup > Download"
                               if "HTTP 403" in str(exc) else f"the backup could not be checked: {exc}") from None
        if urllib.parse.urlsplit(url).scheme != "https":
            raise RuntimeError("the backup could not be checked: the download address does not use HTTPS")
        try:
            facts = self.read(url, folder, row["checksum"], world_name(self.ctl.servers[alias]))
        except Broken as exc:
            self.ctl.journal.backup_checked(row["uuid"], False, {"reason": str(exc)})
            self.ctl.emit("backup_check_failed", map=alias, reason=str(exc))
            raise RuntimeError(f"the backup is not usable: {exc}") from None
        except Exception as exc:
            # The address contains a key, so never show the original error.
            raise RuntimeError(f"the backup could not be downloaded for checking ({type(exc).__name__}); can the controller reach the node?") from None
        self.ctl.journal.backup_checked(row["uuid"], True, facts)
        return facts

    def read(self, url, folder, checksum, world=None):
        kind, _, expected = checksum.partition(":")
        if kind != "sha1" or not re.fullmatch(r"[0-9a-f]{40}", expected):
            raise Broken("the panel has no checksum for it")
        reader = None
        request = url if isinstance(url, urllib.request.Request) else urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with self.open(request, timeout=60) as response:
            reader = Hashed(response)
            worlds, sizes, profiles, tribes, files = {}, {}, 0, 0, 0
            try:
                with tarfile.open(fileobj=reader, mode="r|gz") as archive:
                    for item in archive:
                        path = pathlib.PurePosixPath(item.name)
                        if not item.isfile() or str(path.parent) != folder:
                            raise Broken("it contains something outside the world folder")
                        stream, size = archive.extractfile(item), 0
                        while block := stream.read(1 << 20):
                            size += len(block)
                        if size != item.size:
                            raise Broken("a file in it is cut off")
                        files += 1
                        profiles += path.suffix == ".arkprofile"
                        tribes += path.suffix == ".arktribe"
                        if path.suffix == ".ark":
                            worlds[path.name] = [size, int(item.mtime)]
                        else:
                            sizes[path.name] = [size, int(item.mtime)]
                while reader.read(1 << 20):
                    pass
            except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
                if isinstance(exc, (TimeoutError, ConnectionError)):
                    raise
                raise Broken("the archive is damaged") from None
            except Exception as exc:
                if type(exc).__name__ == "error":  # zlib.error
                    raise Broken("the archive is damaged") from None
                raise
        if reader.digest.hexdigest() != expected:
            raise Broken("the checksum differs from the one the panel recorded")
        if not any(size for size, _ in worlds.values()):
            raise Broken("there is no world file in it")
        if world and not worlds.get(world, [0])[0]:
            raise Broken(f"the world of this map, {world}, is not in it")
        return {"files": files, "worlds": worlds, "sizes": sizes, "profiles": profiles, "tribes": tribes}

    # --- Restoring ---

    def plan(self, alias, uuid):
        """Everything that must be right before the operator may confirm a restore."""
        settings = backup_settings(self.ctl.config)
        if not settings["enabled"] or settings["method"] != "panel":
            raise ValueError("Backups with the panel are not turned on")
        row = self.find(alias, uuid)
        if row["kind"] == "other":
            raise ValueError("This backup was not made by the controller and can contain other files; restore it in the panel")
        if row["status"] != "ready":
            raise ValueError("This backup is not finished or failed")
        if row["check"] and not row["check"]["ok"]:
            raise ValueError("This backup is damaged: " + str(row["check"].get("reason", "")))
        if self.ctl.state(alias) != "offline":
            raise ValueError("Stop the map first; a world can only be restored while the map is offline")
        return row

    def restore(self, alias, uuid, source, *, expected=None):
        """Put back one of the panel's own backups."""
        def apply(row, sid):
            self.ctl.api.restore_backup(sid, uuid)
            self.wait_restored(sid)
        return self.carry_out(alias, source, lambda: self.plan(alias, uuid), lambda row: self.check(alias, row), apply, expected=expected)

    def carry_out(self, alias, source, plan, check, apply, *, prepare=None, cleanup=None, expected=None):
        """Runs under the controller lock, so nothing else can start this map or change the configuration. Never
        starts the map. The steps get the one server ID of this restore; expected is the one that was confirmed."""
        with self.ctl.lock:
            if not self.ctl.enabled or self.ctl.reserved():
                raise ValueError("Controller is read-only or maintenance or an update is pending")
            row = plan()
            sid, folder = self.ctl.sid(alias), world_folder(self.ctl.servers[alias])
            if expected not in (None, sid):
                raise ValueError("The name of this map now stands for another server; choose the backup again")
            operation = self.ctl.journal.begin("restore", [alias], source)
            if operation is None:
                raise ValueError("The operation journal is unavailable, so an interrupted restore could not be noticed; see the console")
            self.restoring = alias
            self.ctl.active = {"action": "restore", "maps": [alias], "source": source, "started": self.ctl.wall()}
            self.ctl.emit("restore_started", map=alias, source=source)
            step, prepared, ok = "check", False, False
            try:
                facts = check(row)
                step = "safety backup"
                self.protect(alias, sid, folder)
                if prepare:
                    step, prepared = "upload", True
                    prepare(row, sid)
                if self.ctl.state(alias) != "offline":
                    raise RuntimeError("the map is not offline any more")
                if not self.ctl.journal.hold(sid):
                    raise RuntimeError("the operation journal is unavailable")
                before = self.listing(sid, folder)
                step = "restore"
                self.ctl.say(f"{alias}: restoring {row['name']}.")
                apply(row, sid)
                step = "result"
                self.compare(before, self.listing(sid, folder), facts)
                ok = True
                if not self.ctl.journal.release(sid):
                    self.ctl.say(f"{alias}: the restore succeeded, but the data folder cannot be written, so the map stays blocked. Check the disk, then type backup accept {alias}.")
            except Exception as exc:
                reason = str(exc) if isinstance(exc, RuntimeError) or type(exc) is ValueError else type(exc).__name__
                changed = step in ("restore", "result")
                self.ctl.say(f"{alias}: RESTORE FAILED ({step}): {reason}. " + (
                    "The world can be incomplete, so the map does not start. Try again, or restore the safety backup." if changed else "Nothing was changed."))
                self.ctl.emit("restore_failed", map=alias, reason=reason, status="world can be incomplete" if changed else "nothing changed")
                return False
            finally:
                self.restoring = self.ctl.active = None
                self.ctl.journal.finish(operation, "completed" if ok else "failed")
                if prepared and cleanup:
                    cleanup(sid)
            self.ctl.say(f"{alias}: world restored from {row['name']}. The map stays offline; start it and check the world.")
            self.ctl.emit("restore_completed", map=alias, source=source)
            return True

    def listing(self, sid, folder):
        """{file: (size, modified)}; empty when a new server has no world folder yet."""
        try:
            listed = self.ctl.api.list_files(sid, folder)["data"]
        except RuntimeError as exc:
            if "HTTP 404" not in str(exc):
                raise
            return {}
        return {item["attributes"]["name"]: (item["attributes"].get("size"), item["attributes"].get("modified_at")) for item in listed}

    def protect(self, alias, sid, folder):
        """A safety backup that was read back, unless there is no world to protect."""
        name = world_name(self.ctl.servers[alias])
        worlds = [found for found, (size, _) in self.listing(sid, folder).items() if found.endswith(".ark") and size and not fnmatch.fnmatch(found, DATED)]
        if not (name in worlds if name else worlds):
            self.ctl.say(f"{alias}: there is no world on this map, so no safety backup is needed.")
            return
        self.ctl.say(f"{alias}: making a safety backup of the current world first.")
        row = self.make(alias, SAFETY, self.clock() + backup_settings(self.ctl.config)["timeout_seconds"])
        self.check(alias, row)
        self.ctl.say(f"{alias}: safety backup ready and read back: {row['name']}.")

    def accept(self, alias, expected=None):
        """The operator looked at the world after an unfinished restore."""
        if not self.ctl.lock.acquire(blocking=False):
            raise ValueError("Controller busy; try again")
        try:
            if alias not in self.ctl.servers or not self.ctl.journal.held(self.ctl.sid(alias)) or expected not in (None, self.ctl.sid(alias)):
                raise ValueError("This map has no unfinished restore")
            if not self.ctl.journal.release(self.ctl.sid(alias)):
                raise ValueError("The data folder of the controller cannot be read or written, so the map stays blocked")
        finally:
            self.ctl.lock.release()
        self.ctl.say(f"{alias}: the current world is accepted; the map can start again.")
        self.ctl.emit("restore_accepted", map=alias)

    def wait_restored(self, sid):
        deadline = self.clock() + RESTORE_SECONDS
        while self.clock() < deadline:
            self.sleep(3)
            try:
                if self.ctl.api.server_status(sid) != "restoring_backup":
                    return
            except (RuntimeError, OSError):
                pass  # a failed question says nothing about the restore
        raise RuntimeError("the panel did not finish within an hour")

    @staticmethod
    def compare(before, after, facts):
        """The panel does not say whether a restore worked, so look at the files themselves. Size alone is not
        enough: a file that was not touched, and does not have the time it has in the backup, was not restored."""
        def wrong(name, size, at):
            found, modified = after.get(name, (None, None))
            if found != size:
                return True
            if modified is None or before.get(name) != (found, modified):
                return False
            return abs(dt.datetime.fromisoformat(modified.replace("Z", "+00:00")).timestamp() - at) > 2
        for name, (size, at) in facts["worlds"].items():
            if wrong(name, size, at):
                raise RuntimeError(f"{name} was not replaced, or does not have the size it has in the backup")
        count = sum(wrong(name, size, at) for name, (size, at) in facts["sizes"].items())
        if count:
            raise RuntimeError(f"{count} files of survivors or tribes were not replaced, or do not have the size they have in the backup")

    # --- Console and dashboard ---

    def view(self):
        settings = backup_settings(self.ctl.config)
        maps = []
        for alias, spec in self.ctl.servers.items():
            if not spec.get("enabled", True):
                continue
            entry = {"map": alias, "error": None, "rows": [], "restoring": self.restoring == alias,
                     "unfinished": self.ctl.journal.held(spec["id"]) and self.restoring != alias}
            maps.append(entry)
            try:
                rows = self.rows(alias)
                entry["rows"] = [{key: row[key] for key in ("uuid", "name", "kind", "created", "status", "bytes", "locked", "check")} for row in rows]
            except Exception as exc:
                entry["error"] = "no permission; give the API account Backup > Read" if "HTTP 403" in str(exc) else "the panel did not answer"
        return {"maps": maps, "retain": settings["retain"], "verify": settings["verify"]}

    def lock(self, alias, uuid):
        """A locked backup is never removed, not by the retention rules and not in the panel."""
        row = self.find(alias, uuid)
        if row["status"] != "ready":
            raise ValueError("This backup is not finished or failed")
        try:
            return self.ctl.api.lock_backup(self.ctl.sid(alias), uuid)
        except RuntimeError as exc:
            raise ValueError("No permission; give the API account Backup > Delete" if "HTTP 403" in str(exc) else "The panel did not answer") from None

    def recheck(self, alias, uuid):
        row = self.find(alias, uuid)
        if row["status"] != "ready" or row["kind"] == "other":
            raise ValueError("Only finished backups made by the controller can be checked")
        try:
            return {key: value for key, value in self.check(alias, row).items() if key != "sizes"}
        except RuntimeError as exc:
            raise ValueError(str(exc)[0].upper() + str(exc)[1:]) from None

    def command(self, parts, change):
        """backup enable|disable|retain|restore|accept|offsite; returns False for other options."""
        if parts[:1] == ["offsite"] and self.offsite:
            self.offsite.command(parts[1:])
            return True
        if parts[:1] == ["accept"] and len(parts) == 2:
            self.accept(parts[1])
        elif parts == ["enable"] or parts == ["disable"]:
            change(enable=parts == ["enable"])
        elif parts[:1] == ["retain"] and (parts[1:] == ["off"] or len(parts) == 4 and all(part.isdigit() for part in parts[1:])):
            change(retain=None if parts[1] == "off" else dict(zip(("last", "daily", "weekly"), map(int, parts[1:]))))
        elif parts[:1] == ["restore"] and len(parts) in (3, 4) and parts[1] in self.ctl.servers and len(parts[2]) >= 8:
            found = [row for row in self.rows(parts[1]) if row["uuid"].startswith(parts[2])]
            if len(found) != 1:
                raise ValueError("Unknown backup; use backup status for the list")
            self.plan(parts[1], found[0]["uuid"])
            if parts[3:] != ["confirm"]:
                self.ctl.say(f"This replaces the world of {parts[1]} with {found[0]['name']}, after a safety backup. "
                             f"To continue, type: backup restore {parts[1]} {parts[2]} confirm")
                return True
            self.restore(parts[1], found[0]["uuid"], "console")
        else:
            return False
        return True

    def status(self, *, force=False):
        for entry in self.view()["maps"]:
            alias = entry["map"]
            if entry["error"]:
                self.ctl.say(f"{alias}: {entry['error']}")
                continue
            if force:
                newest = next((row for row in self.rows(alias) if row["kind"] == "world" and row["status"] == "ready"), None)
                if newest:
                    try:
                        facts = self.check(alias, newest)
                        self.ctl.say(f"{alias}: {newest['name']} is readable: {facts['files']} files, {facts['profiles']} survivors, {facts['tribes']} tribes.")
                    except RuntimeError as exc:
                        self.ctl.say(f"{alias}: {newest['name']}: {exc}")
                    continue
            shown = [row for row in entry["rows"] if row["kind"] != "other"]
            for row in shown[:10]:
                mark = "" if row["check"] is None else " checked" if row["check"]["ok"] else " DAMAGED"
                self.ctl.say(f"{alias}: {row['uuid'][:8]} | {row['name']} | {row['bytes'] / 1048576:.1f} MB | {row['status']}{mark}{' | locked' if row['locked'] else ''}")
            if not shown:
                self.ctl.say(f"{alias}: no world backups yet.")


def switch(store, **wanted):
    """Change the backup section of the configuration through the same checked path as map edit."""
    def edit(config):
        section = config.setdefault("backup", {})
        if "enable" in wanted:
            section["enabled"] = wanted["enable"]
            if wanted["enable"]:
                # The bridge can no longer check saves or archive the shared folder; the panel checks saves too.
                for spec in config["servers"].values():
                    if spec.get("save_verification", {}).get("method") == "bridge":
                        spec["save_verification"]["method"] = "pterodactyl"
                section["method"] = "panel"
                section["coordinated_restart"] = False
                section["timeout_seconds"] = max(600, section.get("timeout_seconds", 0))  # large worlds take minutes
            else:
                section["policy"] = "off"
        if "retain" in wanted:
            if section.get("method") != "panel":
                raise ValueError("Use backup enable first")
            section["retain"] = wanted["retain"]
    store.change(edit)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Hashed:
    """Counts and hashes everything that is read, without keeping it."""

    def __init__(self, stream):
        self.stream, self.digest, self.size = stream, hashlib.sha1(usedforsecurity=False), 0

    def read(self, amount=-1):
        block = self.stream.read(amount)
        self.digest.update(block)
        self.size += len(block)
        if self.size > MAX_ARCHIVE:
            raise Broken("it is too large to check")
        return block


def check_rows(ctl, servers):
    """Findings for the check command: limits and permissions per map."""
    settings, lines = backup_settings(ctl.config), []
    if settings["retain"] and not settings["verify"]:
        lines.append(("WARN", "old backups are not removed, because new ones are not read back (backup.verify is false)"))
    limits = {item["identifier"]: item.get("backup_limit") for item in servers}
    most = sum(settings["retain"].values()) + 1 if settings["retain"] else None
    for alias, spec in ctl.servers.items():
        limit = limits.get(spec["id"])
        if not spec.get("enabled", True) or limit is None:
            continue
        if limit == 0:
            lines.append(("FAIL", f"{alias}: the backup limit is 0; raise it in the admin area of the panel under Build Configuration"))
        elif most and limit <= most:
            lines.append(("WARN", f"{alias}: the backup limit is {limit}, but the retention rules can keep {most - 1}; use a limit of at least {most + 2}"))
        elif not most:
            lines.append(("WARN", f"{alias}: backups are never removed (backup.retain is not set); new ones stop at the limit of {limit}"))
    return lines

