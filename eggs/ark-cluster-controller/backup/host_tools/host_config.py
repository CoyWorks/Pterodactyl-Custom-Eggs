# SPDX-License-Identifier: GPL-3.0-only
"""Shared configuration for standalone ARK backup and restore host tools."""
import json
import os
import pathlib
import re
import stat

ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def absolute(value):
    if not isinstance(value, str) or not pathlib.Path(value).is_absolute():
        raise ValueError("Host paths must be absolute")
    return pathlib.Path(value)


def overlaps(a, b):
    a, b = a.resolve(), b.resolve()
    return a == b or a in b.parents or b in a.parents


def load_config(path):
    path = pathlib.Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Config must be a regular file")
    if os.name == "posix" and (info.st_uid != 0 or info.st_mode & 0o022):
        raise ValueError("Host config must be root-owned and not group/world writable")
    return validate_config(json.loads(path.read_text(encoding="utf-8")))


def validate_config(config):
    if not isinstance(config, dict) or set(config) - {"maps", "cluster", "retain", "world_age_seconds",
                                                       "quiet_seconds", "poll_seconds", "panel_url", "panel_key_file",
                                                       "bridge_backup_dir"}:
        raise ValueError("Invalid host configuration")
    maps = config.get("maps")
    if not isinstance(maps, dict) or not maps:
        raise ValueError("Configure all cluster maps")
    ids = set()
    paths = []
    for alias, spec in maps.items():
        if not isinstance(alias, str) or not ALIAS.fullmatch(alias) or alias == "cluster" or not isinstance(spec, dict):
            raise ValueError("Invalid map alias")
        if set(spec) != {"uuid", "save_dir", "backup_dir", "world_file"}:
            raise ValueError("Invalid map settings")
        uid = spec["uuid"]
        if not isinstance(uid, str) or not UUID.fullmatch(uid) or uid in ids:
            raise ValueError("Invalid or duplicate full map UUID")
        ids.add(uid)
        world = spec["world_file"]
        if not isinstance(world, str) or not re.fullmatch(r"[A-Za-z0-9_. -]+\.ark", world) or world.startswith("."):
            raise ValueError("Expected exact active world filename")
        paths += [absolute(spec["save_dir"]), absolute(spec["backup_dir"])]
    cluster = config.get("cluster")
    if cluster is not None:
        if not isinstance(cluster, dict) or set(cluster) != {"source_dir", "backup_dir"}:
            raise ValueError("Invalid cluster settings")
        paths += [absolute(cluster["source_dir"]), absolute(cluster["backup_dir"])]
    if config.get("bridge_backup_dir") is not None:
        paths.append(absolute(config["bridge_backup_dir"]))
    for index, path in enumerate(paths):
        if any(overlaps(path, other) for other in paths[:index]):
            raise ValueError("Configured live, archive and bridge directories must not overlap")
    for key, default, low, high in (("retain", 25, 1, 1000), ("world_age_seconds", 60, 1, 3600),
                                   ("quiet_seconds", 10, 1, 600), ("poll_seconds", 15, 1, 600)):
        value = config.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Invalid {key}")
    if config.get("panel_key_file") is not None:
        absolute(config["panel_key_file"])
    return config
