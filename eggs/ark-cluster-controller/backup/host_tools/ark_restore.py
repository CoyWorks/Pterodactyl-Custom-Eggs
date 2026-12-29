#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Deliberate host-admin restore tooling; never starts or stops game servers."""
import argparse
import datetime as dt
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request

from ark_archive import (BUNDLE_RE, MAP_RE, archive_time, archives, file_digest, map_member,
                         safe_name, stamp, sync_dir, verify)
from host_config import load_config, overlaps


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class OfflineGuard:
    """Require independent local Docker and Panel UUID/state checks for every peer."""
    def __init__(self, config, *, run=subprocess.run, opener=None):
        self.maps, self.run = config["maps"], run
        url = urllib.parse.urlsplit(config.get("panel_url", ""))
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("Restore requires a configured HTTPS panel origin")
        self.base = url.geturl().rstrip("/")
        key = pathlib.Path(config["panel_key_file"])
        info = key.lstat()
        if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and (info.st_uid != 0 or info.st_mode & 0o077)):
            raise ValueError("Panel read key must be a private root-owned regular file")
        self.token = key.read_text().strip()
        if not self.token or any(c.isspace() for c in self.token):
            raise ValueError("Invalid panel key")
        self.opener = opener or urllib.request.build_opener(NoRedirect())

    def request(self, uuid, suffix=""):
        req = urllib.request.Request(self.base + "/api/client/servers/" + uuid[:8] + suffix,
                                     headers={"Authorization": "Bearer " + self.token, "Accept": "application/json", "User-Agent": "CoyWorks-ARK-Host-Restore/1.0"})
        try:
            with self.opener.open(req, timeout=15) as response:
                return json.loads(response.read(1024 * 1024))["attributes"]
        except Exception:
            raise RuntimeError("Panel read check failed") from None

    def check(self):
        result = self.run(["/usr/bin/docker", "ps", "-a", "--format", "{{.Names}}\\t{{.State}}"],
                          capture_output=True, text=True, check=True, timeout=15)
        states = {}
        for line in result.stdout.splitlines():
            name, sep, state = line.partition("\t")
            if not sep or name in states:
                raise RuntimeError("Invalid Docker state output")
            states[name] = state.strip().lower()
        for alias, spec in self.maps.items():
            uid = spec["uuid"]
            if states.get(uid, "absent") not in ("exited", "created", "absent"):
                raise RuntimeError(f"{alias}: Docker not offline")
            attrs = self.request(uid)
            if attrs.get("uuid") != uid or attrs.get("is_suspended") or attrs.get("is_installing"):
                raise RuntimeError(f"{alias}: Panel identity or status not verified")
            if self.request(uid, "/resources").get("current_state") != "offline":
                raise RuntimeError(f"{alias}: Panel not offline")


def select_archive(directory, world, archive=None, minutes=None, *, now=None):
    if archive is not None:
        if not MAP_RE.fullmatch(archive):
            raise ValueError("Select an exact recognized archive basename")
        path = directory / archive
        if not path.is_file() or path.is_symlink():
            raise ValueError("Restore point unavailable")
        return path
    if type(minutes) is not int or minutes < 0:
        raise ValueError("Specify archive or nonnegative minutes ago")
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(minutes=minutes)
    for path in archives(directory, world):
        if archive_time(path, world) <= cutoff:
            return path
    raise ValueError("No restore point at or before requested time")


def restore_world(spec, archive, guard, *, confirm):
    """Preserve original inode and perform one atomic world-only replacement."""
    if not confirm:
        raise RuntimeError("Explicit restore confirmation required")
    source = pathlib.Path(spec["save_dir"])
    if not source.is_dir() or source.is_symlink():
        raise ValueError("Invalid save directory")
    world = spec["world_file"]
    live = source / world
    if archive.parent.resolve() != pathlib.Path(spec["backup_dir"]).resolve():
        raise ValueError("Archive is outside configured map archive directory")
    guard()
    verify(archive, world)
    previous = stamp(live)
    if not stat.S_ISREG(previous[0]) or previous[3] <= 0:
        raise ValueError("Current world must be a nonempty regular file")
    for suffix in ("-wal", "-journal"):
        if (source / (world + suffix)).exists() or (source / (world + suffix)).is_symlink():
            raise ValueError("World sidecar present; world-only rollback unsafe")
    archive_before = stamp(archive)
    original_info = live.lstat()
    fd, filename = tempfile.mkstemp(prefix=".ark-restore-", suffix=".partial", dir=source)
    temp = pathlib.Path(filename)
    # The game account can write to this directory. Work through the original
    # descriptor, so swapping the name can never redirect a privileged write.
    try:
        with os.fdopen(fd, "w+b") as writer, tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            if any(m.name in (world + "-wal", world + "-journal") for m in members):
                raise ValueError("Archive contains world sidecars; world-only rollback unsafe")
            member = tar.getmember(world)
            with tar.extractfile(member) as reader:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            if os.fstat(writer.fileno()).st_size != member.size:
                raise ValueError("Staged world size mismatch")
            if os.name == "posix":
                os.fchown(writer.fileno(), original_info.st_uid, original_info.st_gid)
                os.fchmod(writer.fileno(), stat.S_IMODE(original_info.st_mode))
            os.fsync(writer.fileno())
            staged = os.fstat(writer.fileno())
        if stamp(archive) != archive_before:
            raise ValueError("Archive changed during restore")
        verify(archive, world)
        guard()
        if stamp(live) != previous:
            raise ValueError("Live world changed; refusing replacement")
        if any((source / (world + suffix)).exists() or (source / (world + suffix)).is_symlink()
               for suffix in ("-wal", "-journal")):
            raise ValueError("World sidecar appeared; refusing replacement")
        when = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        safety = source / (world + "." + when + ".bak")
        os.link(live, safety, follow_symlinks=False)
        sync_dir(source)
        # Recheck source identity after creating the safety link; ctime is
        # expected to change when the link is created.
        if stamp(live)[:5] != previous[:5]:
            raise ValueError("World changed after safety backup; refusing replacement")
        current = temp.lstat()
        if (not stat.S_ISREG(current.st_mode) or (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
                != (staged.st_dev, staged.st_ino, staged.st_size, staged.st_mtime_ns)):
            raise ValueError("Staged world was replaced; refusing replacement")
        os.replace(temp, live)
        sync_dir(source)
        return safety
    finally:
        temp.unlink(missing_ok=True)


def stage_coordinated(config, archive, destination):
    """Validate a bridge bundle into a NEW directory; never apply to live paths."""
    bridge = pathlib.Path(config["bridge_backup_dir"])
    if archive.parent.resolve() != bridge.resolve() or not BUNDLE_RE.fullmatch(archive.name) or archive.is_symlink() or not archive.is_file():
        raise ValueError("Invalid bridge archive")
    if config.get("cluster") is None:
        raise ValueError("Configure all map and cluster paths first")
    meta = archive.with_name(archive.name + ".json")
    if meta.is_symlink() or not meta.is_file() or meta.stat().st_size > 65536:
        raise ValueError("Missing or invalid bridge metadata")
    data = json.loads(meta.read_text())
    if (data.get("archive") != archive.name or data.get("mode") != "coordinated"
            or data.get("include_cluster") is not True or data.get("maps") != sorted(config["maps"])
            or data.get("verified") is not True or data.get("sha256") != file_digest(archive)):
        raise ValueError("Bundle is not a verified coordinated full-roster snapshot")
    destination = pathlib.Path(destination)
    if not destination.is_absolute() or destination.exists() or destination.is_symlink():
        raise ValueError("Destination must be a new absolute staging directory")
    paths = [bridge, pathlib.Path(config["cluster"]["source_dir"]), pathlib.Path(config["cluster"]["backup_dir"])]
    for spec in config["maps"].values():
        paths += [pathlib.Path(spec["save_dir"]), pathlib.Path(spec["backup_dir"])]
    if any(overlaps(destination, path) for path in paths):
        raise ValueError("Staging directory must be outside all live and archive directories")
    archive_before = stamp(archive)
    names = set()
    worlds = {f"maps/{alias}/{spec['world_file']}" for alias, spec in config["maps"].items()}
    # Validate complete inventory prior to creating any files. Never extractall.
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = member.name
            parts = name.split("/")
            if not safe_name(name) or name in names or not member.isfile():
                raise ValueError("Unsafe bundle member")
            if parts[0] == "maps":
                if len(parts) != 3 or parts[1] not in config["maps"] or not map_member(parts[2], config["maps"][parts[1]]["world_file"]):
                    raise ValueError("Unexpected map member")
            elif parts[0] != "cluster" or len(parts) < 2:
                raise ValueError("Unexpected bundle scope")
            if name in worlds and member.size <= 0:
                raise ValueError("Empty world in bundle")
            names.add(name)
        if not worlds <= names or len(names) != data.get("file_count"):
            raise ValueError("Incomplete bundle inventory")
    # Reject collisions between directory prefixes and regular filenames.
    if any("/".join(name.split("/")[:n]) in names for name in names for n in range(1, len(name.split("/")))):
        raise ValueError("Conflicting bundle paths")
    destination.mkdir(mode=0o700, parents=False)
    try:
        (destination / "cluster").mkdir(mode=0o700)
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                if member.name not in names or not member.isfile():
                    raise ValueError("Bundle changed during staging")
                out = destination.joinpath(*member.name.split("/"))
                out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tar.extractfile(member) as reader, out.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, length=1024 * 1024)
                    writer.flush()
                    os.fsync(writer.fileno())
                if out.stat().st_size != member.size:
                    raise ValueError("Staged size mismatch")
        if stamp(archive) != archive_before or file_digest(archive) != data["sha256"]:
            raise ValueError("Bundle changed during staging")
        (destination / ".verified-bundle.json").write_text(json.dumps(data, indent=2) + "\n")
        return destination
    except Exception:
        # Keep failed staging separate; do not delete arbitrary paths or allow
        # mistaken application. Completion marker is written only on success.
        raise RuntimeError("Staging failed; incomplete directory retained; DO NOT apply") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--map", required=True)
    rs = sub.add_parser("restore-world")
    rs.add_argument("--map", required=True)
    choice = rs.add_mutually_exclusive_group(required=True)
    choice.add_argument("--archive")
    choice.add_argument("--minutes-ago", type=int)
    stage = sub.add_parser("stage-coordinated")
    stage.add_argument("--archive", required=True)
    stage.add_argument("--destination", required=True)
    sub.add_parser("check-offline")
    args = parser.parse_args()
    os.umask(0o077)
    config = load_config(args.config)
    if args.action == "list":
        spec = config["maps"][args.map]
        for path in archives(pathlib.Path(spec["backup_dir"]), spec["world_file"]):
            try:
                status = verify(path, spec["world_file"])
            except Exception:
                status = "INVALID"
            print(f"{archive_time(path, spec['world_file']).isoformat()} {path.stat().st_size} bytes {status} {path.name}")
        return
    if args.action == "stage-coordinated":
        destination = stage_coordinated(config, pathlib.Path(config["bridge_backup_dir"]) / args.archive, args.destination)
        print(f"Verified bundle staged at {destination}; no live files changed.")
        return
    if os.name != "posix" or os.geteuid() != 0:
        raise RuntimeError("Offline check/restore requires authorized Linux host administrator (root)")
    guard = OfflineGuard(config)
    guard.check()
    if args.action == "check-offline":
        print("All configured maps offline in Docker and Panel.")
        return
    spec = config["maps"][args.map]
    world = pathlib.Path(spec["save_dir"]) / spec["world_file"]
    archive = select_archive(pathlib.Path(spec["backup_dir"]), spec["world_file"], args.archive, args.minutes_ago)
    print(f"Current world: {world.name}, {world.stat().st_size} bytes, last modified "
          f"{dt.datetime.fromtimestamp(world.stat().st_mtime, dt.timezone.utc).isoformat()}")
    print(f"Selected: {archive.name} ({archive_time(archive, spec['world_file']).isoformat()})")
    print("WORLD-ONLY ROLLBACK: profiles, tribes, other maps and transfer data remain unchanged. Risk of duplicated/lost items or dinos.")
    if input(f"Type RESTORE {args.map} to continue: ").strip() != f"RESTORE {args.map}":
        print("Cancelled; no files changed.")
        return
    import fcntl
    with (pathlib.Path(spec["backup_dir"]) / ".backup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        safety = restore_world(spec, archive, guard.check, confirm=True)
    print(f"Original world retained: {safety}. Maps remain offline; verify before manually starting.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
