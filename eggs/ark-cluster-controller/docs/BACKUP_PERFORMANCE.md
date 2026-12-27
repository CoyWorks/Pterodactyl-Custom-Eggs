# Backup performance validation (#21)

## Reproduction

Run from the controller directory with Python 3.12+ on a machine with sufficient temporary space:

```sh
python3 tests/benchmark_backup.py --archives 25 --world-mib 36 --scopes 2
```

The benchmark uses temporary directories and synthetic incompressible bytes, not any ARK installation or real saves. Each scope contains 25 archives; the second includes a small synthetic cluster-transfer entry. It then takes one additional map-only snapshot at retention capacity, verifies one old archive was evicted and checks the exact digest-read count.

Each snapshot includes source hashing, compression, archive validation, publication, post-publication verification and scoped retention. The configurable quiet delay is deliberately disabled for timing. Cold status clears the process-local cache; forced status bypasses it. Warm status must issue zero digest reads for the unchanged archives. The at-capacity snapshot must hash only the new published archive (source and temporary archive are also hashed as part of normal snapshot creation).

## Recorded result — 2026-12-27

Local development Windows environment, Python 3.13.17, controller 0.3.5-dev. Storage/CPU specification was not recorded. The bridge and original benchmark source matched the merged GitHub blob IDs before running the extended benchmark.

| Measurement | 25 archives, one scope | 50 archives, two scopes |
| --- | ---: | ---: |
| Synthetic world size | 36 MiB | 36 MiB |
| Compressed archive store | 900.28 MiB | 1,800.57 MiB |
| Snapshot range (all initial snapshots) | 0.9677–1.0744 s | 0.9701–1.0662 s |
| Warm status | 0.0242 s | 0.0460 s |
| Forced SHA-256 status | 0.6321 s | 1.3169 s |
| Cold status | 0.6428 s | 1.3227 s |
| At-capacity snapshot | not measured | 1.0437 s |
| Warm status digest reads | not instrumented | 0 |
| At-capacity published archive digest reads | not instrumented | 1 (new archive only) |
| Retention evictions | not measured | 1 |

Two-scope snapshot ranges: map-only 0.9701–1.0261 s (median 0.9818 s); map+cluster 0.9940–1.0662 s (median 1.0227 s). Warm status was roughly 28.6 times faster than forced verification in this run.

## Acceptance and limitations

- Unchanged archive contents were not rehashed during warm status; explicit recheck and changed metadata invalidate cached verification.
- At capacity, only the new published archive was read for SHA-256 validation; unrelated scopes and retained unchanged archives were not rehashed. Regression tests also assert unrelated scope isolation with a **cold** cache.
- A corrupt/partial new archive cannot evict a valid prior point: the automated regression suite requires the new published archive to pass verification before pruning.
- The measured warm snapshot time stays near one second as the archive store fills. The fix removes repeated full-archive reads; it does not make metadata enumeration constant time. Cold/forced status, changed archives and cache evictions still incur full reads.
- These are realistic-sized synthetic files, not a Linux/Wings storage throughput guarantee or a successful ASE restore test. Run BK-07 on the intended staging storage before enabling required backup policies; leave room for the stability wait, larger worlds, filesystem variability and other workloads.

See [staging acceptance](STAGING_ACCEPTANCE.md) and [backup integration](BACKUP.md) for deployment gates.
