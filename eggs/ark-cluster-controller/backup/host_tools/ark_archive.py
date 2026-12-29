# SPDX-License-Identifier: GPL-3.0-only
"""Legacy-compatible watcher archives with verified publication and retention."""
import datetime as dt
import gzip
import hashlib
import json
import logging
import os
import pathlib
import re
import stat
import tarfile
import tempfile

MAP_RE = re.compile(r"ark-save-(\d{8}T\d{6})\.(\d{6,9})Z(?:-([a-f0-9]{24}))?\.tar\.gz")
CLUSTER_RE = re.compile(r"ark-cluster-(\d{8}T\d{6})\.(\d{6})Z-([a-f0-9]{24})\.tar\.gz")
BUNDLE_RE = re.compile(r"restore-\d{8}T\d{6}-[a-f0-9]{32}\.tar\.gz")


def digest(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return digest(stream)


def stamp(path):
    info = path.lstat()
    return (info.st_mode, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def safe_name(name):
    if not isinstance(name, str) or "\\" in name or any(ord(char) < 32 or char in ':*?"<>|' for char in name):
        return False
    return all(part not in ("", ".", "..") and not part.endswith((".", " "))
               and not re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.IGNORECASE)
               for part in name.split("/"))


def map_member(name, world):
    return (safe_name(name) and "/" not in name
            and (name in (world, world + "-wal", world + "-journal")
                 or pathlib.PurePosixPath(name).suffix.lower() in (".arkprofile", ".arktribe", ".arktributetribe")))


def inventory(source, world=None):
    if not source.is_dir() or source.is_symlink():
        raise ValueError("Source directory unavailable")
    result = {}
    if world is not None:
        for path in source.iterdir():
            if map_member(path.name, world):
                item = stamp(path)
                if not stat.S_ISREG(item[0]):
                    raise ValueError("Non-regular map save entry")
                result[path.name] = item
        if world not in result or result[world][3] == 0:
            raise ValueError("Current world missing or empty")
    else:
        for root, dirs, names in os.walk(source, followlinks=False):
            for name in sorted(dirs + names):
                path = pathlib.Path(root) / name
                rel = path.relative_to(source).as_posix()
                item = stamp(path)
                if not safe_name(rel) or not (stat.S_ISDIR(item[0]) or stat.S_ISREG(item[0])):
                    raise ValueError("Unsupported cluster entry")
                result[rel] = item
    return result


def marker(files, world):
    if world is not None:
        payload = files[world][1:]  # same identity as the original watcher
    else:
        payload = {name: (x[0], x[3], x[2], x[4], x[5]) for name, x in files.items()}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]


def archive_time(path, world):
    match = (MAP_RE if world is not None else CLUSTER_RE).fullmatch(path.name)
    if not match:
        raise ValueError("Unrecognized archive filename")
    return dt.datetime.strptime(match[1], "%Y%m%dT%H%M%S").replace(
        tzinfo=dt.timezone.utc, microsecond=int(match[2][:6].ljust(6, "0")))


def archives(directory, world):
    pattern = MAP_RE if world is not None else CLUSTER_RE
    candidates = []
    for path in directory.iterdir():
        if pattern.fullmatch(path.name) and path.is_file() and not path.is_symlink():
            try:
                candidates.append((archive_time(path, world), path.stat().st_mtime_ns, path))
            except (ValueError, OSError):
                logging.warning("Invalid archive filename preserved: %s", path.name)
    return [x[2] for x in sorted(candidates, reverse=True)]


def sync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def verify(path, world=None, expected=None, hashes=None, *, sidecar=True):
    """Validate all archive members and gzip CRC; new archives also have SHA-256 sidecars."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("Archive must be regular")
    inventory_names = set()
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            name = member.name
            if (not safe_name(name) or name in inventory_names or
                    (world is not None and (not map_member(name, world) or not member.isfile())) or
                    (world is None and not (member.isfile() or member.isdir()))):
                raise ValueError("Unsafe or duplicate archive member")
            inventory_names.add(name)
            if name == world and member.size <= 0:
                raise ValueError("Empty world")
            if expected is not None:
                item = expected.get(name)
                if item is None or (stat.S_ISREG(item[0]) != member.isfile()) or (member.isfile() and item[3] != member.size):
                    raise ValueError("Archive inventory mismatch")
            if member.isfile():
                with tar.extractfile(member) as stream:
                    checksum = digest(stream)
                if hashes is not None and hashes.get(name) != checksum:
                    raise ValueError("Archive content mismatch")
        if world is not None and world not in inventory_names:
            raise ValueError("World absent")
        if expected is not None and inventory_names != set(expected):
            raise ValueError("Archive inventory mismatch")
    with gzip.open(path, "rb") as raw:
        while raw.read(1024 * 1024):
            pass
    meta = path.with_name(path.name + ".json")
    if sidecar and (meta.exists() or meta.is_symlink()):
        if meta.is_symlink() or not meta.is_file() or meta.stat().st_size > 65536:
            raise ValueError("Invalid checksum sidecar")
        data = json.loads(meta.read_text())
        if data.get("archive") != path.name or data.get("sha256") != file_digest(path):
            raise ValueError("Archive checksum mismatch")
        return "sha256"
    return "legacy-crc"


def publish(source, output, files, world, identity, *, now):
    if world is not None:
        seconds, nanos = divmod(files[world][4], 10**9)
        prefix = dt.datetime.fromtimestamp(seconds, dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        name = f"ark-save-{prefix}.{nanos:09d}Z-{identity}.tar.gz"
    else:
        prefix = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        name = f"ark-cluster-{prefix}-{identity}.tar.gz"
    target = output / name
    # Compute source hashes and verify the source inventory again after copying.
    hashes = {name: file_digest(source / name) for name, item in files.items() if stat.S_ISREG(item[0])}
    fd, temp = tempfile.mkstemp(prefix=".ark-watcher-", suffix=".partial", dir=output)
    os.close(fd)
    temporary = pathlib.Path(temp)
    try:
        with tarfile.open(temporary, "w:gz", compresslevel=3) as tar:
            for entry in sorted(files):
                tar.add(source / entry, arcname=entry, recursive=False)
        verify(temporary, world, files, hashes, sidecar=False)
        if inventory(source, world) != files:
            raise ValueError("Source changed during backup")
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        # Publish an integrity checksum before the archive name;
        # readers never see a newly-published archive without a checksum.
        meta = target.with_name(target.name + ".json")
        meta_data = {"archive": target.name, "sha256": file_digest(temporary),
                     "scope": "independent-world" if world is not None else "independent-cluster",
                     "created_at": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()}
        with meta.open("x", encoding="utf-8") as stream:
            json.dump(meta_data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
        except Exception:
            meta.unlink(missing_ok=True)
            raise
        sync_dir(output)
        return target
    finally:
        temporary.unlink(missing_ok=True)


def prune(output, world, retain):
    """Only valid, recognized restore points count towards retention."""
    verified = []
    for path in archives(output, world):
        try:
            verify(path, world)
            verified.append(path)
        except Exception:
            logging.warning("Invalid archive preserved for investigation: %s", path.name)
    for path in verified[retain:]:
        path.unlink()
        meta = path.with_name(path.name + ".json")
        if meta.is_file() and not meta.is_symlink():
            meta.unlink()
    sync_dir(output)
