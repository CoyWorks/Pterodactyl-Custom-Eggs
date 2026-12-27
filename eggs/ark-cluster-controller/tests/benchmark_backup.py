"""Synthetic local bridge benchmark; never reads an actual ARK server or save."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from test_integrations import bridge


def elapsed(fn):
    start = time.perf_counter()
    result = fn()
    return round(time.perf_counter() - start, 4), result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives", type=int, default=6)
    parser.add_argument("--world-mib", type=int, default=36)
    parser.add_argument("--scopes", type=int, choices=(1, 2), default=1,
                        help="Benchmark one map-only scope, or both map-only and map+cluster")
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
        scopes = [payload]
        if args.scopes == 2:
            (root / "cluster" / "transfer").write_bytes(b"synthetic transfer")
            scopes.append(dict(payload, include_cluster=True))
        snapshots = {}
        for scope in scopes:
            name = "map+cluster" if scope["include_cluster"] else "map-only"
            snapshots[name] = [elapsed(lambda: service.snapshot(scope))[0] for _ in range(args.archives)]
        with patch.object(bridge, "file_digest", wraps=bridge.file_digest) as digest:
            warm, _ = elapsed(service.status)
            warm_reads = digest.call_count
        full, _ = elapsed(lambda: service.status(force=True))
        service.cache.clear()
        cold, _ = elapsed(service.status)
        # One more map-only snapshot after filling retention *and* warming
        # every existing scope. Confirm that a real retention cycle occurs.
        before = set((root / "output").glob("*.tar.gz"))
        with patch.object(bridge, "file_digest", wraps=bridge.file_digest) as digest:
            at_capacity, point = elapsed(lambda: service.snapshot(payload))
            published_reads = [call.args[0].name for call in digest.call_args_list
                               if call.args[0].name.startswith("restore-")]
        after = set((root / "output").glob("*.tar.gz"))
        if (warm_reads != 0 or published_reads != [point["archive"]] or
                len(before - after) != 1 or len(after) != args.archives * args.scopes):
            raise RuntimeError("Unexpected rehash or retention outcome")
        print(json.dumps({"synthetic_world_mib": args.world_mib, "archives_per_scope": args.archives,
            "scopes": args.scopes, "archives": len(after),
            "compressed_total_mib": round(sum(p.stat().st_size for p in after) / 2**20, 2),
            "snapshot_seconds": snapshots, "warm_status_seconds": warm, "warm_status_digest_reads": warm_reads,
            "forced_status_seconds": full, "cold_status_seconds": cold,
            "at_capacity_snapshot_seconds": at_capacity, "at_capacity_published_digest_reads": len(published_reads),
            "retention_evicted": len(before - after),
            "notes": "Synthetic incompressible files; configured quiet wait disabled; not production throughput."}, indent=2))


if __name__ == "__main__":
    main()
