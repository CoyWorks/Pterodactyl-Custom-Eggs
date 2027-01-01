# SPDX-License-Identifier: GPL-3.0-only
"""Folders for configuration, secrets and data, and moving files of older versions into them.

Files are renamed, never copied, so no second copy of a key is left behind.
"""
import json
import os
import pathlib
import stat
import urllib.parse

KEY_GLOBS = ("api.key", "backup.key", "webui.key", "webui-users.key", "offsite.key", "discord-bot.key", "rcon.*.key", "discord.*.key")
CONFIG_FILES = ("controller.json", "controller.json.previous", "webui.json", "settings-profiles.json", "player-list.json", "join.json")
DATA_FILES = ("scheduler-state.json", ".shutdown-incomplete", ".update-prepared")
FOLDERS = {"config": 0o755, "secrets": 0o700, "data": 0o700}
# The controller writes these itself, so the most recent one is right.
NEWEST_WINS = ("controller.json.previous", "scheduler-state.json")


class LayoutError(ValueError):
    """Files need attention from the operator; nothing was moved."""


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


def known_files(folder):
    """User files directly in a folder, whether it is the server root or a new folder."""
    names = [name for name in (*CONFIG_FILES, *DATA_FILES) if os.path.lexists(folder / name)]
    return names + sorted({path.name for pattern in KEY_GLOBS for path in folder.glob(pattern)})


def regular(path, label):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise LayoutError(f"{label} must be an ordinary file, not a link or folder")
    return path.read_bytes()


def unused_example(name, raw):
    """The example that an older installer writes when it does not find controller.json."""
    try:
        return name == "controller.json" and is_example(json.loads(raw))
    except (ValueError, AttributeError, TypeError):
        return False


def adopt(root, say):
    """Move files from the server root to their folders. Safe to repeat after an interruption."""
    root = pathlib.Path(root)
    make_folders(root)
    moves, conflicts = [], []
    for name in known_files(root):
        source, target = root / name, locate(root, name)
        old = regular(source, name)
        if os.path.lexists(target):
            new = regular(target, target.relative_to(root))
            if old != new and new.strip():
                if not old.strip():
                    moves.append((source, None))  # an empty file has nothing to keep
                    continue
                if unused_example(name, old):
                    moves.append((source, target.with_name(name + ".example")))
                    continue
                if name not in NEWEST_WINS:
                    conflicts.append(f"{name} and {target.relative_to(root)}")
                    continue
                if source.stat().st_mtime < target.stat().st_mtime:
                    moves.append((source, target.with_name(name + ".older")))
                    continue
                moves.append((target, target.with_name(name + ".older")))
        moves.append((source, target))
    if conflicts:
        raise LayoutError(f"different versions of the same file exist: {'; '.join(conflicts)}. "
                          "Keep the right one in the folder and delete the one in the server root")
    for source, target in moves:
        if target is None:
            source.unlink()
        else:
            os.replace(source, target)
    if moves:
        say(f"Moved {len({source.name for source, _ in moves})} file(s) from the server root to the folders config, secrets and data.")
    return bool(moves)


def restore(root, say):
    """Move files back to the server root, where versions up to 0.5 expect them."""
    root = pathlib.Path(root)
    moves = []
    for folder in FOLDERS:
        for name in known_files(root / folder):
            if locate(root, name).parent.name != folder:
                continue
            if os.path.lexists(root / name):
                raise LayoutError(f"{name} already exists in the server root")
            regular(root / folder / name, f"{folder}/{name}")
            moves.append((root / folder / name, root / name))
    for source, target in moves:
        os.replace(source, target)
    say(f"ROLLBACK READY: moved {len(moves)} file(s) back to the server root. Install version 0.5.0 now; "
        "starting this version again moves them back to the folders.")
