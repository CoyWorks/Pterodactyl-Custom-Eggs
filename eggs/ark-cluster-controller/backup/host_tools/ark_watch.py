#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Watch one map or shared CrossARK storage; never issue game commands."""
import argparse
import logging
import os
import pathlib
import time

from ark_archive import archives, inventory, marker, publish, prune, verify
from host_config import load_config


class Watcher:
    def __init__(self, config, scope, *, clock=time.monotonic, wall=time.time):
        self.scope, self.clock, self.wall = scope, clock, wall
        if scope == "cluster":
            spec = config.get("cluster")
            if spec is None:
                raise ValueError("No cluster storage configured")
            self.world, self.source = None, pathlib.Path(spec["source_dir"])
        else:
            spec = config["maps"][scope]
            self.world, self.source = spec["world_file"], pathlib.Path(spec["save_dir"])
        self.output = pathlib.Path(spec["backup_dir"])
        self.retain = config.get("retain", 25)
        self.age = config.get("world_age_seconds", 60)
        self.quiet = config.get("quiet_seconds", 10)
        self.poll = config.get("poll_seconds", 15)
        self.pending = self.since = self.latest = None
        self.output.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.output.is_symlink() or not self.output.is_dir():
            raise ValueError("Invalid archive directory")

    def initialize(self):
        for path in archives(self.output, self.world):
            identity = path.name.rsplit("-", 1)[-1].removesuffix(".tar.gz")
            if len(identity) == 24:
                try:
                    verify(path, self.world)
                except Exception:
                    continue
                self.latest = identity
                break

    def check(self):
        files = inventory(self.source, self.world)
        identity = marker(files, self.world)
        # Use the complete inventory to ensure even non-world changes settle.
        if self.pending != files:
            self.pending, self.since = files, self.clock()
            return None
        if identity == self.latest or self.clock() - self.since < self.quiet:
            return None
        if self.world is not None:
            current = files[self.world]
            if self.wall() * 10**9 - max(current[4:]) < self.age * 10**9:
                return None
        # Older archives can already contain this exact identity, e.g. after a
        # watcher restart. Validate before skipping; never overwrite existing.
        for path in archives(self.output, self.world):
            if self.world is not None and path.name.endswith("-" + identity + ".tar.gz"):
                try:
                    verify(path, self.world)
                    self.latest = identity
                    return None
                except Exception:
                    if self.world is not None:
                        raise ValueError("Existing same-identity archive is invalid; quarantine manually")
        path = publish(self.source, self.output, files, self.world, identity, now=self.wall())
        self.latest = identity
        prune(self.output, self.world, self.retain)
        logging.info("Created verified %s restore point: %s", self.scope, path.name)
        return path

    def run(self):
        import fcntl
        with (self.output / ".backup.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.initialize()
            previous_error = None
            logging.info("Watching scope %s; retaining %d valid archives", self.scope, self.retain)
            while True:
                try:
                    self.check()
                    previous_error = None
                except Exception as exc:
                    self.pending = self.since = None
                    if str(exc) != previous_error:
                        logging.warning("Backup check failed; prior restore points preserved: %s", exc)
                        previous_error = str(exc)
                time.sleep(self.poll)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--scope", required=True, help="Map alias or cluster")
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Watcher(load_config(args.config), args.scope).run()


if __name__ == "__main__":
    main()
