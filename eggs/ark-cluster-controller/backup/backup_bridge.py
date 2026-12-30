#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Node-side allowlisted ARK snapshot bridge. No shell, Docker socket or remote restore."""
from collections import OrderedDict
import datetime as dt
import hashlib
import json
import math
import os
import pathlib
import re
import stat
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
import zlib

# Install this file alongside the controller's ark_integrations.py.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "app"))  # in the repository; on a host it is next to this file
from ark_integrations import RejectRedirect, envelope, local_secret, spool_write, verify_envelope, USER_AGENT

ID = re.compile(r"[0-9a-f]{32}")
NAME = re.compile(r"[a-z0-9_-]+")
ARCHIVE = re.compile(r"restore-[0-9]{8}T[0-9]{6}-[0-9a-f]{32}\.tar\.gz")

DIGEST = re.compile(r"[a-f0-9]{64}")
CACHE_LIMIT = 4096


def stream_digest(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return stream_digest(stream)


def file_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Non-regular snapshot entry")
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def regular_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Non-regular archive or sidecar")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


def verification_key(archive, sidecar, *, optional=False):
    first = regular_stamp(archive)
    try:
        meta = regular_stamp(sidecar)
    except FileNotFoundError:
        if not optional:
            raise
        meta = None
    return first, meta


def verify_archive(path, hashes):
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        if len(members) != len(hashes) or {m.name for m in members} != set(hashes):
            raise ValueError("Archive inventory mismatch")
        for member in members:
            if not member.isfile():
                raise ValueError("Unexpected archive member")
            with archive.extractfile(member) as stream:
                if stream_digest(stream) != hashes[member.name]:
                    raise ValueError("Archive content hash mismatch")


def atomic_metadata(path, data):
    fd, tmp = tempfile.mkstemp(prefix=".snapshot-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(json.dumps(data, sort_keys=True).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


class Bridge:
    def __init__(self, config, *, clock=time.time, sleep=time.sleep, offline_check=None):
        self.config, self.clock, self.sleep = config, clock, sleep
        self.spool = pathlib.Path(config["spool_path"])
        self.output = pathlib.Path(config["backup_path"])
        self.maps = config["maps"]
        if not isinstance(self.maps, dict) or not self.maps:
            raise ValueError("At least one map required")
        for alias, item in self.maps.items():
            if not NAME.fullmatch(alias) or not re.fullmatch(r"[a-f0-9]{8}", item["id"]):
                raise ValueError("Invalid host map configuration")
            world = item["world_file"]
            if pathlib.Path(world).name != world or not world.endswith(".ark"):
                raise ValueError("world_file must be a basename ending .ark")
            if not pathlib.Path(item["save_dir"]).is_absolute():
                raise ValueError("save_dir must be absolute")
        if len({item["id"] for item in self.maps.values()}) != len(self.maps):
            raise ValueError("Duplicate map IDs")
        if not self.spool.is_absolute() or not self.output.is_absolute():
            raise ValueError("Bridge paths must be absolute")
        self.keep = config.get("retain", 25)
        self.quiet = config.get("quiet_seconds", 5)
        if type(self.keep) is not int or not 1 <= self.keep <= 1000 or type(self.quiet) is not int or not 1 <= self.quiet <= 120:
            raise ValueError("Invalid retention/stability interval")
        self.secret = local_secret(config["secret_file"])
        self.offline_check = offline_check or self.all_offline
        self.output.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.cache = OrderedDict()
        self.watcher_stores = self.watcher_config(config.get("watcher_archives", {}))

    def all_offline(self):
        url = urllib.parse.urlsplit(self.config["panel_url"])
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("Invalid panel origin")
        token = local_secret(self.config["panel_read_key_file"]).decode()
        opener = urllib.request.build_opener(RejectRedirect())
        for item in self.maps.values():
            request = urllib.request.Request(url.geturl().rstrip("/") + f"/api/client/servers/{item['id']}/resources",
                                             headers={"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": USER_AGENT})
            with opener.open(request, timeout=10) as response:
                attrs = json.loads(response.read(65536))["attributes"]
            if attrs.get("current_state") != "offline":
                return False
        return True

    def inventory(self, maps, include_cluster):
        files = {}
        for alias in maps:
            spec = self.maps[alias]
            source = pathlib.Path(spec["save_dir"])
            if not source.is_dir() or source.is_symlink():
                raise ValueError("Save directory unavailable")
            found = False
            for path in sorted(source.iterdir()):
                if path.name == spec["world_file"]:
                    found = True
                elif path.suffix not in (".arkprofile", ".arktribe", ".arktributetribe"):
                    continue
                files[f"maps/{alias}/{path.name}"] = (path, file_stamp(path))
            if not found:
                raise ValueError("Current world missing")
        if include_cluster:
            source = pathlib.Path(self.config["cluster_dir"])
            if not source.is_absolute() or not source.is_dir() or source.is_symlink():
                raise ValueError("Cluster directory unavailable")
            for root, dirs, names in os.walk(source, followlinks=False):
                for name in dirs:
                    if not stat.S_ISDIR((pathlib.Path(root) / name).lstat().st_mode):
                        raise ValueError("Unsupported cluster directory entry")
                for name in names:
                    path = pathlib.Path(root) / name
                    files[f"cluster/{path.relative_to(source).as_posix()}"] = (path, file_stamp(path))
        return files

    def watcher_config(self, raw):
        if not isinstance(raw, dict) or set(raw) - {"maps", "cluster"}:
            raise ValueError("Invalid watcher archive configuration")
        maps = raw.get("maps", {})
        if not isinstance(maps, dict) or set(maps) - set(self.maps) or len(maps) > 20:
            raise ValueError("Invalid watcher map aliases")
        specs = [(alias, self.maps[alias]["world_file"], spec) for alias, spec in maps.items()]
        if raw.get("cluster") is not None:
            specs.append((None, None, raw["cluster"]))
        stores = []
        paths = []
        protected = [self.spool.resolve(), self.output.resolve()]
        if specs:
            protected.append(pathlib.Path(self.config["cluster_dir"]).resolve())
        protected.extend(pathlib.Path(spec["save_dir"]).resolve() for spec in self.maps.values())
        for alias, world, spec in specs:
            if not isinstance(spec, dict) or set(spec) != {"directory", "retain"}:
                raise ValueError("Invalid watcher store")
            directory = pathlib.Path(spec["directory"])
            retain = spec["retain"]
            if not directory.is_absolute() or directory.is_symlink() or type(retain) is not int or not 1 <= retain <= 1000:
                raise ValueError("Invalid watcher store path or retention")
            resolved = directory.resolve()
            if any(resolved == other or resolved in other.parents or other in resolved.parents
                   for other in [*protected, *paths]):
                raise ValueError("Watcher directories must be distinct from other stores and saves")
            paths.append(resolved)
            stores.append((alias, world, resolved, retain))
        return stores

    def cached_verify(self, archive, sidecar, verify, *, identity, optional=False, force=False):
        # Process-local cache keyed by regular-file and sidecar identity.
        # A restore always needs a fresh independent check.
        path = str(archive)
        if force:
            self.cache.pop(path, None)
        try:
            key = (identity, verification_key(archive, sidecar, optional=optional))
            previous = self.cache.get(path)
            if previous is not None and previous[0] == key:
                self.cache.move_to_end(path)
                return previous[1], previous[2]
            self.cache.pop(path, None)
            method = verify()
            if not method or key[1] != verification_key(archive, sidecar, optional=optional):
                return None, None
            checked = dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc).isoformat()
            self.cache[path] = (key, method, checked)
            while len(self.cache) > CACHE_LIMIT:
                self.cache.popitem(last=False)
            return method, checked
        except (OSError, ValueError, TypeError, KeyError, EOFError, AttributeError, OverflowError, tarfile.TarError, zlib.error):
            self.cache.pop(path, None)
            return None, None

    def read_metadata(self, path):
        if regular_stamp(path)[2] > 65536:
            raise ValueError("Oversized metadata")
        item = json.loads(path.read_bytes())
        name = item["archive"]
        maps = item["maps"]
        if (not ARCHIVE.fullmatch(name) or path.name != name + ".json" or
                item["mode"] not in ("independent", "coordinated") or
                not isinstance(maps, list) or not maps or len(maps) > 100 or
                any(not isinstance(alias, str) or not NAME.fullmatch(alias) for alias in maps) or
                sorted(set(maps)) != maps or type(item["include_cluster"]) is not bool or
                item["verified"] is not True or not DIGEST.fullmatch(item["sha256"]) or
                type(item["file_count"]) is not int or item["file_count"] < 1):
            raise ValueError("Invalid snapshot metadata")
        timestamp = dt.datetime.fromisoformat(item["created_at"])
        if timestamp.tzinfo is None:
            raise ValueError("Missing timezone")
        return {key: item[key] for key in ("archive", "mode", "maps", "include_cluster", "created_at", "verified", "sha256", "file_count")}

    def metadata(self, scope=None, *, force=False):
        points = []
        for path in self.output.glob("restore-*.tar.gz.json"):
            try:
                meta_stamp = regular_stamp(path)
                item = self.read_metadata(path)
                if scope is not None and (item["mode"], item["maps"], item["include_cluster"]) != scope:
                    continue
                archive = self.output / item["archive"]
                method, checked = self.cached_verify(
                    archive, path, lambda: "sha256" if file_digest(archive) == item["sha256"] else None,
                    identity=("bridge", item["sha256"]), force=force)
                item["verified"] = method == "sha256" and regular_stamp(path) == meta_stamp
                item["checked_at"] = checked if item["verified"] else None
                points.append(item)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(points, key=lambda item: (item["created_at"], item["archive"]), reverse=True)

    def watcher_status(self, *, force=False):
        if not self.watcher_stores:
            return []
        # The host-only verifier is installed next to this script. Import only
        # when configured so old standalone bridge installations keep working.
        helper = str(pathlib.Path(__file__).resolve().parent / "host_tools")
        if helper not in sys.path:
            sys.path.insert(0, helper)
        from ark_archive import MAP_RE, CLUSTER_RE, archive_time, verify
        rows = []
        for alias, world, directory, retain in self.watcher_stores:
            row = {"scope": "independent-world" if alias is not None else "independent-cluster",
                   "map": alias, "retain": retain, "available": False,
                   "sha256_count": 0, "legacy_crc_count": 0, "invalid_count": 0,
                   "latest": None, "latest_archive": None, "latest_verification": None, "checked_at": None}
            rows.append(row)
            try:
                if directory.is_symlink() or not directory.is_dir() or directory.resolve() != directory:
                    continue
                pattern = MAP_RE if world is not None else CLUSTER_RE
                candidates = []
                for path in directory.iterdir():
                    if pattern.fullmatch(path.name):
                        try:
                            candidates.append((archive_time(path, world), path))
                        except (ValueError, OSError):
                            row["invalid_count"] += 1
                row["available"] = True
                for date, path in sorted(candidates, reverse=True):
                    sidecar = path.with_name(path.name + ".json")
                    method, checked = self.cached_verify(path, sidecar, lambda: verify(path, world),
                                                        identity=("watcher", world), optional=True, force=force)
                    if method not in ("sha256", "legacy-crc"):
                        row["invalid_count"] += 1
                        continue
                    row["sha256_count" if method == "sha256" else "legacy_crc_count"] += 1
                    if row["latest"] is None:
                        row.update(latest=date.isoformat(), latest_archive=path.name,
                                   latest_verification=method, checked_at=checked)
            except OSError:
                row["available"] = False
        return rows

    def status(self, *, force=False):
        points = self.metadata(force=force)
        scopes = {}
        for item in points:
            key = (item["mode"], tuple(item["maps"]), item["include_cluster"])
            scope = scopes.setdefault(key, {"mode": item["mode"], "maps": item["maps"],
                                           "include_cluster": item["include_cluster"], "retain": self.keep,
                                           "verified_count": 0, "latest": None})
            if item["verified"]:
                scope["verified_count"] += 1
                if scope["latest"] is None:
                    scope["latest"] = item["created_at"]
        return {"restore_points": points[:20], "scopes": list(scopes.values())[:20],
                "watcher_scopes": self.watcher_status(force=force)}

    def snapshot(self, payload):
        names = payload["maps"]
        mode, include_cluster = payload["mode"], payload["include_cluster"]
        if mode == "coordinated":
            if set(names) != set(self.maps) or not include_cluster or not self.offline_check():
                raise ValueError("Coordinated backup requires all configured maps offline")
        first = self.inventory(names, include_cluster)
        fresh = payload["fresh_after"]
        for alias, timestamp in fresh.items():
            stamp = first[f"maps/{alias}/{self.maps[alias]['world_file']}"][1]
            if stamp[2] / 1e9 < timestamp:
                raise ValueError("World save is older than requested SaveWorld")
        self.sleep(self.quiet)
        if self.inventory(names, include_cluster) != first:
            raise ValueError("Source changed during stability interval")
        hashes = {name: file_digest(path) for name, (path, _) in first.items()}
        stamp = dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc)
        name = f"restore-{stamp.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex}.tar.gz"
        archive = self.output / name
        fd, tmp = tempfile.mkstemp(prefix=".restore-", suffix=".partial", dir=self.output)
        os.close(fd)
        temp = pathlib.Path(tmp)
        try:
            with tarfile.open(temp, "w:gz", compresslevel=3) as tar:
                for arcname, (path, _) in first.items():
                    tar.add(path, arcname=arcname, recursive=False)
            verify_archive(temp, hashes)
            if self.inventory(names, include_cluster) != first:
                raise ValueError("Source changed during archive creation")
            if mode == "coordinated" and not self.offline_check():
                raise ValueError("Map became active during coordinated backup")
            with temp.open("r+b") as stream:
                os.fsync(stream.fileno())
            digest = file_digest(temp)
            os.replace(temp, archive)
            meta = {"archive": name, "mode": mode, "maps": sorted(names), "include_cluster": include_cluster,
                    "created_at": stamp.isoformat(), "verified": True, "sha256": digest,
                    "file_count": len(first)}
            atomic_metadata(self.output / (name + ".json"), meta)
            # Retention is separate per selection/mode/cluster scope; no partial
            # or corrupted restore point may evict a valid point.
            points = [item for item in self.metadata((mode, sorted(names), include_cluster)) if item["verified"]]
            if not any(item["archive"] == name for item in points):
                raise ValueError("New restore point failed post-publication verification; retention skipped")
            older = [item for item in points if item["archive"] != name]
            for old in older[self.keep - 1:]:
                (self.output / old["archive"]).unlink(missing_ok=True)
                (self.output / (old["archive"] + ".json")).unlink(missing_ok=True)
                self.cache.pop(str(self.output / old["archive"]), None)
            return meta
        finally:
            temp.unlink(missing_ok=True)

    def world_stat(self, name):
        # Request supplies an alias only: no caller-controlled filesystem paths.
        spec = self.maps[name]
        source = pathlib.Path(spec["save_dir"])
        if not source.is_dir() or source.is_symlink():
            raise ValueError("Save directory unavailable")
        inode, size, mtime_ns, ctime_ns = file_stamp(source / spec["world_file"])
        return {"map": name, "server_id": spec["id"], "world_file": spec["world_file"],
                "stamp": {"mtime_ns": mtime_ns, "size": size, "inode": inode, "ctime_ns": ctime_ns}}

    def check_request(self, payload, ident):
        if set(payload) != {"id", "issued", "action", "maps", "mode", "fresh_after", "include_cluster"} or payload["id"] != ident:
            raise ValueError("Invalid request")
        issued = payload["issued"]
        if type(issued) not in (int, float) or not math.isfinite(issued) or not -10 <= self.clock() - issued <= 300:
            raise ValueError("Expired or future request")
        if payload["action"] not in ("status", "verify", "backup", "world_stat"):
            raise ValueError("Unsupported action")
        names = payload["maps"]
        if (not isinstance(names, list) or any(not isinstance(n, str) or n not in self.maps for n in names)
                or len(set(names)) != len(names)):
            raise ValueError("Invalid map selection")
        if payload["action"] == "backup" and not names:
            raise ValueError("Empty backup selection")
        if payload["mode"] not in ("independent", "coordinated") or type(payload["include_cluster"]) is not bool:
            raise ValueError("Invalid backup scope")
        fresh = payload["fresh_after"]
        if (not isinstance(fresh, dict) or any(n not in names or type(t) not in (int, float) or not math.isfinite(t)
                                             or t < 0 or t > self.clock()+10 for n, t in fresh.items())):
            raise ValueError("Invalid freshness request")
        if payload["action"] == "world_stat" and (len(names) != 1 or fresh or payload["include_cluster"] or payload["mode"] != "independent"):
            raise ValueError("Invalid world metadata scope")
        if payload["action"] in ("status", "verify") and (names or fresh or payload["include_cluster"] or payload["mode"] != "independent"):
            raise ValueError("Invalid status scope")

    def process(self, path):
        ident = path.stem
        if not ID.fullmatch(ident) or path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
            return
        response = self.spool / "responses" / path.name
        if response.exists():
            return  # do not execute duplicate claims
        try:
            payload = verify_envelope(json.loads(path.read_bytes()), self.secret)
        except (ValueError, OSError):
            return  # do not respond to unauthenticated messages
        try:
            self.check_request(payload, ident)
            # Durable claim before any backup; a bridge restart leaves an
            # unconfirmed result, which blocks required maintenance.
            spool_write(response, (json.dumps(envelope({"id": ident, "pending": True}, self.secret)) + "\n").encode())
            if payload["action"] in ("status", "verify"):
                result = self.status(force=payload["action"] == "verify")
            elif payload["action"] == "world_stat":
                result = self.world_stat(payload["maps"][0])
            else:
                result = self.snapshot(payload)
            result = {"id": ident, "ok": True, **result}
        except Exception as exc:
            # Exception classes are useful for diagnostics without exposing paths, keys or player IDs.
            print(f"Backup bridge request failed ({type(exc).__name__})", file=sys.stderr, flush=True)
            result = {"id": ident, "ok": False, "reason": "request rejected or snapshot failed"}
            if payload.get("action") == "world_stat" and isinstance(exc, FileNotFoundError):
                result["retryable"] = True
        spool_write(response, (json.dumps(envelope(result, self.secret)) + "\n").encode())
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def run(self):
        import fcntl
        with (self.output / ".bridge-lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            while True:
                for path in sorted((self.spool / "requests").glob("*.json")):
                    try:
                        self.process(path)
                    except OSError:
                        pass
                # Expired inputs and durable claims cannot be replayed (request TTL 300s).
                for path in (self.spool / "requests").glob("*.json"):
                    try:
                        if ID.fullmatch(path.stem) and not path.is_symlink() and self.clock() - path.stat().st_mtime > 86400:
                            path.unlink()
                    except OSError:
                        pass
                for path in (self.spool / "responses").glob("*.json"):
                    try:
                        if ID.fullmatch(path.stem) and not path.is_symlink() and self.clock() - path.stat().st_mtime > 86400:
                            path.unlink()
                    except OSError:
                        pass
                self.sleep(1)


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2:
        raise SystemExit("Usage: backup_bridge.py /etc/ark-backup-bridge/config.json")
    Bridge(json.loads(pathlib.Path(sys.argv[1]).read_text())).run()
