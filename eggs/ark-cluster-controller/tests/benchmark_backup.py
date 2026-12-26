"""Synthetic local bridge benchmark; never reads an actual ARK server or save."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time

from test_integrations import bridge


def elapsed(fn):
    start = time.perf_counter()
    result = fn()
    return round(time.perf_counter() - start, 4), result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", type=int, default=6)
    parser.add_argument("--world-mib", type=int, default=36)
    args = parser.parse_args()
    if not 2 <= args.archives <= 25 or not 1 <= args.world_mib <= 64:
        parser.error("Use 2–25 archives and 1–64 MiB per world")
    with tempfile.TemporaryDirectory(prefix="ark-synthetic-benchmark-") as temp:
        root = Path(temp)
        for directory in ("spool", "saves", "cluster", "output"):
            (root / directory).mkdir()
        (root / "key").write_text("synthetic-key")
        with (root / "saves" / "World.ark").open("wb") as stream:
            for _ in range(args.world_mib):
                stream.write(os.urandom(1024 * 1024))
        service = bridge.Bridge({
            "spool_path": str(root / "spool"), "backup_path": str(root / "output"),
            "secret_file": str(root / "key"), "maps": {"sample": {
                "id": "01234567", "save_dir": str(root / "saves"), "world_file": "World.ark"}},
            "cluster_dir": str(root / "cluster"), "quiet_seconds": 1, "retain": args.archives,
        }, sleep=lambda _: None)
        payload = {"maps": ["sample"], "mode": "independent", "include_cluster": False, "fresh_after": {}}
        snapshots = [elapsed(lambda: service.snapshot(payload))[0] for _ in range(args.archives)]
        warm, _ = elapsed(service.status)
        full, _ = elapsed(lambda: service.status(force=True))
        service.cache.clear()
        cold, _ = elapsed(service.status)
        print(json.dumps({"synthetic_world_mib": args.world_mib, "archives": args.archives,
            "compressed_total_mib": round(sum(p.stat().st_size for p in (root / "output").glob("*.tar.gz")) / 2**20, 2),
            "snapshot_seconds": snapshots, "warm_status_seconds": warm,
            "forced_status_seconds": full, "cold_status_seconds": cold,
            "notes": "Synthetic incompressible files; configured quiet wait disabled; not production throughput."}, indent=2))


if __name__ == "__main__":
    main()
