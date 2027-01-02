# SPDX-License-Identifier: GPL-3.0-only
"""Folders for configuration, secrets and data."""
import os
import pathlib
import urllib.parse

KEY_GLOBS = ("api.key", "backup.key", "webui.key", "webui-users.key", "offsite.key", "discord-bot.key", "rcon.*.key", "discord.*.key")
CONFIG_FILES = ("controller.json", "controller.json.previous", "webui.json", "settings-profiles.json", "player-list.json", "join.json")
FOLDERS = {"config": 0o755, "secrets": 0o700, "data": 0o700}


class LayoutError(ValueError):
    """A folder needs attention from the operator."""


def locate(root, name):
    folder = "secrets" if name.endswith(".key") else "config" if name in CONFIG_FILES else "data"
    return pathlib.Path(root) / folder / name


def is_example(config):
    host = urllib.parse.urlsplit(config.get("panel_url", "")).hostname or ""
    return host.endswith(".example.invalid")


def make_folders(root):
    """Create the folders; also when run as root they belong to the owner of the server files."""
    root = pathlib.Path(root)
    for name, mode in FOLDERS.items():
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise LayoutError(f"{name} must be an ordinary folder")
        if not path.exists():
            path.mkdir(mode)
            if os.name == "posix" and os.geteuid() == 0:
                owner = root.stat()
                os.chown(path, owner.st_uid, owner.st_gid)
        elif mode == 0o700 and path.stat().st_mode & 0o077:
            path.chmod(mode)
