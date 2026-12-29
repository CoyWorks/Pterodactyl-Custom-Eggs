# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in observation of the exact active world file after confirmed ASE RCON."""
import copy
import datetime as dt
import pathlib
import re
import threading
from ark_integrations import TransientMetadataError

DEFAULTS = {"enabled": False, "method": "pterodactyl", "file": None,
            "timeout_seconds": 120, "poll_interval_seconds": 2, "stable_seconds": 5}
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)


def verification_settings(spec):
    raw = spec.get("save_verification", {})
    if not isinstance(raw, dict) or set(raw) - set(DEFAULTS):
        raise ValueError("Invalid save_verification settings")
    settings = {**DEFAULTS, **raw}
    if type(settings["enabled"]) is not bool or settings["method"] not in ("pterodactyl", "bridge"):
        raise ValueError("Invalid save verification enabled/method")
    path = settings["file"]
    if path is not None:
        if (not isinstance(path, str) or len(path) > 512 or not path.endswith(".ark")
                or any(not re.fullmatch(r"[A-Za-z0-9_. -]+", x) or x in (".", "..") for x in path.split("/"))):
            raise ValueError("World file must be an exact relative .ark path")
        if settings["method"] == "bridge" and str(pathlib.PurePosixPath(path).parent) != "ShooterGame/Saved/SavedArks":
            raise ValueError("Bridge verification requires the standard SavedArks path")
    elif settings["enabled"]:
        raise ValueError("Enabled save verification requires an exact world file")
    for key, low, high in (("timeout_seconds", 5, 600), ("poll_interval_seconds", 1, 30), ("stable_seconds", 1, 120)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError(f"Invalid save_verification.{key}")
    if settings["stable_seconds"] + settings["poll_interval_seconds"] >= settings["timeout_seconds"]:
        raise ValueError("Save verification timeout must exceed stability plus poll interval")
    return settings


def timestamp_ns(value):
    # Compare source timestamps against the same source baseline, not the
    # controller's wall clock. Reject timezone-naive or invalid timestamps.
    if not isinstance(value, str):
        raise ValueError("Invalid world modification timestamp")
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("World modification timestamp has no timezone")
    delta = parsed.astimezone(dt.timezone.utc) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 10**9 + delta.microseconds * 1000


def validate_stamp(stamp, bridge=False):
    fields = {"mtime_ns", "size", "inode", "ctime_ns"} if bridge else {"mtime_ns", "size"}
    if (not isinstance(stamp, dict) or set(stamp) != fields
            or any(type(v) is not int or v < 0 for v in stamp.values())
            or stamp["mtime_ns"] == 0 or stamp["size"] == 0):
        raise ValueError("Invalid or empty regular world file metadata")
    return stamp.copy()


def panel_stamp(response, filename):
    if not isinstance(response, dict) or not isinstance(response.get("data"), list):
        raise ValueError("Invalid file listing")
    matches = [entry["attributes"] for entry in response["data"]
               if isinstance(entry, dict) and isinstance(entry.get("attributes"), dict)
               and entry["attributes"].get("name") == filename]
    if not matches:
        raise TransientMetadataError("Exact active world file temporarily missing")
    if len(matches) != 1:
        raise ValueError("Exact active world file ambiguous")
    row = matches[0]
    if row.get("is_file") is not True or row.get("is_symlink") is not False:
        raise ValueError("Active world must be a regular non-symlink file")
    return validate_stamp({"mtime_ns": timestamp_ns(row.get("modified_at")), "size": row.get("size")})


def is_fresh(baseline, stamp):
    if stamp["mtime_ns"] > baseline["mtime_ns"]:
        return True
    # A same-timestamp new inode with advancing ctime is observable on the
    # bridge. A mere size change with a coarse panel mtime is not sufficient.
    return (stamp["mtime_ns"] == baseline["mtime_ns"] and "inode" in stamp
            and stamp["inode"] != baseline["inode"] and stamp["ctime_ns"] > baseline["ctime_ns"])


class SaveVerifier:
    def __init__(self, ctl):
        self.ctl = ctl
        self.lock = threading.Lock()
        self.records = {}

    def sample(self, name, spec, settings, timeout):
        path = pathlib.PurePosixPath(settings["file"])
        if settings["method"] == "bridge":
            result = self.ctl.backup.world_stat(name, timeout=timeout)
            if result.get("server_id") != spec["id"] or result.get("world_file") != path.name:
                raise ValueError("Bridge world identity mismatch")
            return validate_stamp(result.get("stamp"), bridge=True)
        return panel_stamp(self.ctl.api.list_files(spec["id"], str(path.parent), timeout=timeout), path.name)

    def record(self, name, spec, status, stamp=None):
        with self.lock:
            old = self.records.get(name, {})
            old = old if old.get("spec") == spec else {}
            row = {**old, "spec": copy.deepcopy(spec), "status": status, "attempt_at": self.ctl.wall()}
            if stamp is not None:
                row.update(verified_at=self.ctl.wall(), stamp=stamp.copy())
            self.records[name] = row

    def execute(self, name, spec, rcon):
        settings = verification_settings(spec)
        if not settings["enabled"]:
            rcon()
            self.record(name, spec, "rcon-confirmed")
            self.ctl.emit("save_rcon_confirmed", map=name, status="rcon-confirmed")
            self.ctl.say(f"{name}: World Saved (ARK RCON confirmation; disk durability not independently verified)")
            return None
        stage = "baseline"
        try:
            baseline = self.sample(name, spec, settings, min(15, settings["timeout_seconds"]))
            stage = "rcon"
            rcon()
            self.ctl.emit("save_rcon_confirmed", map=name, status="rcon-confirmed")
            self.ctl.say(f"{name}: World Saved confirmed via RCON; checking file.")
            stage = "file"
            deadline = self.ctl.clock() + settings["timeout_seconds"]
            candidate = None
            first_seen = None
            latest_mtime = baseline["mtime_ns"]
            while self.ctl.clock() < deadline:
                remaining = deadline - self.ctl.clock()
                try:
                    stamp = self.sample(name, spec, settings, min(15, remaining))
                except (TransientMetadataError, TimeoutError, ConnectionError):
                    candidate, first_seen = None, None
                    self.ctl.say(f"{name}: World metadata temporarily unavailable; retrying.")
                    remaining = deadline - self.ctl.clock()
                    if remaining > 0:
                        self.ctl.sleep(min(settings["poll_interval_seconds"], remaining))
                    continue
                now = self.ctl.clock()
                if now >= deadline:
                    break
                if stamp["mtime_ns"] < latest_mtime:
                    raise ValueError("World file timestamp regressed")
                latest_mtime = stamp["mtime_ns"]
                if not is_fresh(baseline, stamp):
                    candidate, first_seen = None, None
                elif stamp != candidate:
                    candidate, first_seen = stamp, now
                    self.ctl.emit("save_file_updated", map=name, status="observed")
                    self.ctl.say(f"{name}: World file updated; waiting for stability.")
                elif now - first_seen >= settings["stable_seconds"]:
                    self.record(name, spec, "verified", stamp)
                    self.ctl.emit("save_verified", map=name, status="verified")
                    self.ctl.say(f"{name}: SAVE VERIFIED (fresh stable file, not proof of durable storage)")
                    return stamp
                remaining = deadline - self.ctl.clock()
                if remaining > 0:
                    self.ctl.sleep(min(settings["poll_interval_seconds"], remaining))
            raise TimeoutError("World file verification timed out")
        except Exception as exc:
            status = "timeout" if isinstance(exc, TimeoutError) else "failed"
            self.record(name, spec, status)
            self.ctl.emit("save_verification_" + status, map=name, status=status,
                          reason=f"{stage} verification {status}")
            # Never include paths, raw payloads, token or server response in logs.
            raise RuntimeError(f"Save verification {status} ({stage}); no successful save recorded") from None

    def summary(self, name, spec=None):
        spec = self.ctl.servers[name] if spec is None else spec
        if not verification_settings(spec)["enabled"]:
            return "file-verification=disabled"
        with self.lock:
            row = self.records.get(name)
            if not row or row.get("spec") != spec:
                return "file-verification=no current attempt"
            last = row.get("verified_at")
            at = dt.datetime.fromtimestamp(last, dt.timezone.utc).isoformat() if last is not None else "never"
            return f"file-verification={row['status']} last_verified={at}"

    def show(self, target):
        with self.ctl.lock:
            for name in self.ctl.selected(target, include_disabled=True):
                self.ctl.say(f"{name}: {self.summary(name)}")


def backup_freshness(names, results, fallback):
    # Use the observed file timestamp, from the source clock, where verified.
    # Otherwise preserve the legacy SaveWorld request-time freshness check.
    return {name: results[name]["mtime_ns"] / 10**9 if results.get(name) is not None else fallback
            for name in names}
