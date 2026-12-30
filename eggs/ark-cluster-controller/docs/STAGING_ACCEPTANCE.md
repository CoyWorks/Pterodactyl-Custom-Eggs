# ARK SE staging acceptance and release gates

This runbook records the end-to-end checks that remain after the automated regression suite. It does not certify a production deployment. Run power, restore, failure-injection and transfer tests **only on explicitly approved disposable staging maps**, never on an existing live cluster.

## 1. Prepare an isolated cluster

- Use two disposable ASE servers (TheIsland and Ragnarok), separate Panel IDs, allocations, save volumes, CrossARK ID and transfer directory. Never mount or restore production data into these tests.
- Create a dedicated staging controller with a staging-only non-admin Client API account and private RCON endpoints. Start with `enabled: false`, `autostart: false`, all optional features disabled and independent power automation disabled.
- Record the repository commit, controller version, Panel/Wings versions, game server build, game egg name/revision, startup/stop configuration (redacted), and configured timeouts. Confirm the roster with `map list` and `status all`; compare IDs against the staging Panel.
- If using the bridge or standalone watchers, use separate service configuration, spool, credentials and output directories. Verify the services can read only intended sources, and the controller cannot read host save directories or invoke host commands.
- Take initial safety snapshots of the disposable cluster. Provide enough disk capacity for retention tests. Use test players and test items only; record non-sensitive identifiers or aggregate counts, never API tokens, RCON passwords, webhook URLs, player IDs or archive contents.
- Run the automated suite from the controller source directory before installing the same revision:
  ```sh
  python3 -m unittest discover -s tests -v
  python3 build_egg.py --check
  ```

Record each test as **PASS**, **FAIL** or **NOT RUN** with a UTC timestamp and a short redacted observation. Do not mark an issue complete solely because its unit tests pass.

## 2. SaveWorld verification (#13)

Follow [Save verification](SAVE_VERIFICATION.md). Test the exact active world file, not a dated backup or profile.

| Test | Procedure and expected result |
| --- | --- |
| SV-01 Panel metadata | Enable the Pterodactyl backend on both maps with the minimum file-list permission. With both maps running, modify a harmless staging world marker on each map. Record the active world file mtime and size from the host, run `save all`, then `save-status all`. Both aliases must report SAVE VERIFIED after the configured stability interval; record the newer host mtimes. |
| SV-02 Bridge metadata | Configure the authenticated bridge and switch both maps to its backend. Repeat SV-01 with fresh changes. Confirm identity, exact world filename and advancing metadata. The staging controller must not require Panel file-list permission with this backend. |
| SV-03 Failure gate | On staging only, configure one map with a syntactically valid but nonexistent active world filename or temporarily remove its metadata access. Reload and run `stop all force`. It must fail before any new stop signal; both maps must remain running. Repeat with `restart all force`. Restore the correct configuration and permissions. |
| SV-04 RCON failure | Temporarily replace one staging RCON secret with an invalid protected value, then run `save all` and `stop all force`. A coincidental autosave must not turn RCON failure into success. Both maps remain running after the failed stop. Restore the credential without putting it in the evidence log. |

For a host-side observation, use `stat --format='%n %y %s %i' "$WORLD_FILE"` with the actual staging file path. Capture before/after rather than assuming a success message proves durable storage. Do not touch the live world file to manufacture a timestamp change.

## 3. Player-aware maintenance (#3)

Enable `players.enabled`, ordinary defer/skip policy and short staging-only countdowns. Keep `force_after_deadline: false`.

- PA-01: connect a Steam test client, then an Epic test client to each supported map. Verify `players all` reports occupied rather than empty; verify the count returns to zero after disconnect. Do not record player names.
- PA-02: with an occupied map, request `stop all` and `restart all`. Verify neither map receives a stop signal.
- PA-03: with both maps empty, run a planned scheduled restart with warnings. Join one staging map during countdown. Verify countdown/maintenance is deferred or skipped and both maps stay running.
- PA-04: simulate an unavailable player probe on one staging map. Unknown must not be interpreted as empty; no ordinary unattended stop. Return the probe to normal, disconnect both clients and confirm an empty-map scheduled restart succeeds.
- PA-05: separately verify an explicit force override bypasses only presence. SV-03/SV-04 must still block it.

### Announced manual forced maintenance (#29)

- MF-01: connect a disposable Steam or Epic client to a running staging target. Run `restart all force in 30s` with warning milestones below 30s. Confirm in-game broadcasts and Discord events, remain connected through the deadline, and verify saves, graceful shutdown, start and actual readiness. Repeat with a single-map stop and the other client platform.
- MF-02: queue a countdown, verify `maintenance status`, attempt conflicting operations/config edits and cancel. Confirm no power requests; verify a due calendar occurrence is skipped, a pending calendar job prevents a new countdown and a new process does not replay the manual timer.
- MF-03: with a staging-only controlled warning or mandatory save/verification/backup failure, confirm no new stop signal. Record the observed failure event. Do not treat Discord delivery as proof of an in-game warning.

## 4. Scheduling (#4)

Use [Maintenance](MAINTENANCE.md) with an explicit IANA time zone and times a few minutes in the future. Disable or remove test schedules after each case.

- SC-01: configure a save schedule for one alias and a separate restart for a group. `schedule preview` must resolve correct targets, time zone and policies without sending RCON or power requests. Verify history shows the actual operation outcomes.
- SC-02: schedule a restart for both maps with one deliberately offline. Verify only the originally running selected map restarts; the offline map remains offline. Do not use a coordinated backup for this case unless every unselected map is already offline.
- SC-03: configure two overlapping power jobs for one minute. Verify journal claims, deterministic first-job precedence and skipped conflicting job. Configure a disjoint job and verify it is not cancelled merely by the other map changing intent.
- SC-04: after a non-disruptive save schedule completes, stop and start the **staging controller in read-only mode** (or with all staging maps already offline), retain the scheduler journal, re-enable deliberately, and verify an already claimed occurrence is not replayed. Keep autostart off. Check missed times are not replayed; use the automated fake-clock tests for DST boundaries rather than changing the Wings host clock.
- SC-05: confirm that a manual or scheduled operation cannot overlap another controller operation. Capture outcomes from `schedule history` and console; distinguish a claimed/accepted operation from confirmed game readiness.

## 5. Graceful shutdown and final save (#23)

Do these tests on disposable maps before adopting an existing ARK game egg. Record the specific stop configuration and game build, since results may differ between eggs.

- GS-01: bypass the controller for this isolated test only. Place a uniquely identifiable staging marker **after** a confirmed SaveWorld. Use the game server's ordinary Panel Stop button (never Kill). Record exit state and world-file metadata. Start it again and verify whether the late marker survived. Repeat for both map eggs. Record whether stop actually persisted the marker; if not, report the exact egg behavior as a failure and keep the gate open.
- GS-02: with an independent pre-stop backup enabled, run `stop all` on empty staging maps. Observe first confirmed saves, backup completion, a second confirmed save on every running map, then the first stop signal. Record the final save-to-stop interval and verify no backup runs inside it. Verify the maps become offline and restart manually for a persistence check.
- GS-03: the automated regression test injects a final-save failure after successful backup. In staging, only if a controlled fault can be injected reliably **after** the first saves and before the final save, confirm neither map receives a stop signal. Otherwise record NOT RUN for the live case and retain the automated regression evidence.

The final interval is not zero: parallel-worker completion, optional file stability verification, player checks and API calls still exist. The controller does not freeze clients or guarantee an atomic save/stop boundary.

## 6. Backup and restore (#5, #21)

Use [Backup](BACKUP.md) and [host tools](../backup/host_tools/README.md).

- BK-01: with both staging maps running, request `backup all` and inspect `backup status`. Compare archive inventory and SHA-256 sidecars against the actual staging files. Independent archives must never claim coordinated consistency.
- BK-02: set required backup policy and deliberately make the staging spool unavailable. Verify `stop all` and `restart all` refuse all new stop signals. Restore the spool and confirm recovery.
- BK-03: configure coordinated restart, initially leave an unselected peer running, and request a single-map restart. It must abort before stopping. Then test a full-roster coordinated restart: record both maps offline, successful archive verification and only then start signals. Verify cluster transfer data is included. Repeat with a deliberately unavailable **staging** archive destination during the coordinated offline phase (use pre-stop policy off to isolate that phase); failed offline backup must leave maps offline. Recover manually.
- BK-04: run standalone watchers on separate disposable directories. Confirm each actual save and transfer change produces its own verified point, retention is scoped, and a partial/corrupt test archive cannot evict a valid point.
- BK-05: carry out the world-only restore drill on the disposable cluster using the host tools' deliberate restore workflow. Record selected timestamp, checksum, original safety copy, ownership and successful ASE load. Verify the known staging world marker rolls back. Confirm profiles, tribes and transfer storage are not advertised as rolled back.
- BK-06: use `stage-coordinated` with a verified coordinated bundle into a fresh isolated staging directory. Validate the completion marker, exact full roster and cluster file inventory. On a disposable cluster only, follow the documented manual full-cluster recovery procedure with every map offline and independent safety copies; verify a test survivor, tribe, tame and transfer item can be recovered without missing or duplicated records. A successful extraction alone is not a successful restore.
- BK-07: when the backup cache implementation is installed, benchmark with realistic **synthetic** or disposable saves near configured retention. If available in the tested revision, run `python3 tests/benchmark_backup.py --archives 25 --world-mib 36 --scopes 2` (requires approximately 1.8 GiB of temporary archive storage, plus source and overhead). The synthetic baseline and measurement caveats are in [Backup performance](BACKUP_PERFORMANCE.md). Record archive count and size, cold/warm status, forced recheck, snapshot durations, quiet interval and hardware/storage type. Repeat across multiple scopes and after changing a test archive. Verify warm scans avoid full digest reads of unchanged archives, retention does not read other scopes' contents, and corrupt snapshots do not evict valid backups. Cold scans and metadata enumeration can still grow with stored points; measure rather than promising constant duration. Never use production archives for destructive corruption tests.

## 7. Discord (#6, #17)

- DC-01: provision a dedicated test-channel webhook per [Discord](DISCORD.md). Run `discord test`; record the UTC reception time from Discord and confirm no unexpected mentions. Queued/accepted output alone is not delivery.
- DC-02: during the preceding staging tests, confirm reception of configured maintenance countdown/deferral, operation completion/failure, health transition/recovery and backup success/failure events. Verify routing/severity filters on distinct test destinations and that no player names or secrets appear.
- DC-03: revoke only the disposable test webhook or use an invalid staging URL within the supported configuration format. Verify a generic delivery failure and that SaveWorld and ordinary staging operations are unaffected. Restore the webhook or disable the destination. Use automated mocked tests for HTTP 429/backoff; do not intentionally flood Discord.
- DC-04: inspect the automated HTTP header tests (Discord, Panel, bridge). A real successful DC-01 is required for the Discord delivery acceptance gate; do not infer Cloudflare behavior from a mock.

## Installing and updating

- UP-01: install the egg from the release on a new staging server. Record the installation log and the version line.
- UP-02: with both maps running, run `update prepare`, then Reinstall and Start. Confirm in the game consoles that no map was saved, stopped or started by the controller, that autostart was skipped once, and that health returns to READY.
- UP-03: run `update prepare`, then `update cancel`. Confirm that a normal controller Stop saves and stops the maps again.

## Evidence and gate checklist

**REPORTED OK** means that the maintainer confirmed on 2026-12-30 that the 0.5.0 functions work on the staging cluster, but that the individual cases were not recorded. It is weaker than PASS. Record new runs as PASS or FAIL with a time and observation, in particular the restore drills (#5) and stop persistence (#23) before changing those areas.

Copy this table for each tested revision. Use the test IDs above and redact paths, IDs and credentials before attaching any evidence to GitHub.

| Issue | Mandatory staging evidence | Result | UTC / evidence |
| --- | --- | --- | --- |
| #13 | SV-01–04, both exact world files and both backends | REPORTED OK | 2026-12-29 14:08: save of Ragnarok verified (bridge or panel backend not recorded) |
| #3 | PA-01–05, Steam and Epic presence | REPORTED OK | no details recorded |
| #29 | MF-01–03, announced forced maintenance | REPORTED OK | no details recorded |
| #4 | SC-01–05, journal and restart behavior | REPORTED OK | no details recorded |
| #23 | GS-01–03, egg stop persistence and final save gate | PASS | 2026-12-30: placed object still present after a stop through the controller and after the map's own Stop |
| #5 | BK-01–06, verified restore drills | REPORTED OK | no details recorded |
| #21 | BK-07, scoped near-retention performance and corruption | REPORTED OK | no details recorded |
| #6 | DC-01–03, real channel and event routing | REPORTED OK | 2026-12-29: messages received in the real channel |
| Updating | UP-01–03, release install and update with running maps | REPORTED OK | 2026-12-29 22:37: rc.3 to rc.4 with Ragnarok running; map stayed up, autostart skipped, health ready at first poll |
| #17 | DC-01, DC-04, real delivery plus HTTP header tests | REPORTED OK | 2026-12-29: messages received in the real channel; header tests are automated |

### Release candidate 0.6.0

Reported by the maintainer for v0.6.0-rc.1 on node1.

| Test | Expected | Result |
| --- | --- | --- |
| Update from 0.5.0 with `update prepare` and a running map | Files move to `config`, `secrets` and `data`; the map keeps running | PASS, 2026-12-30 |
| `check` | Per map and between the maps; no unexpected FAIL | PASS, 2026-12-30: no problems found |
| Stop with **Force** in the dashboard while a player is listed | The map is saved, then stops; the history shows a forced stop | NOT RUN |
| Dashboard: cards, History and Status | Real values; two maps next to each other | NOT RUN |
| Stop one map, then stop and start the controller normally | That map stays offline, the other one starts | PASS, 2026-12-30 |
| Kill the controller during a save (**Kill** in the panel) and start it | `INTERRUPTED` in the console; nothing is repeated | PASS, 2026-12-30 |
| Remove the account from one map for 30 minutes | `map_missing`, later `map_found`; no power action | NOT RUN |
| `update prepare rollback` and 0.5.0 | Files are back; the map keeps running | NOT RUN on a real panel; the maintainer does not need it. Covered by CI with the published 0.5.0 files |
| #23: place an object, press Stop of the map itself, start it | Object is still there | PASS, 2026-12-30 |

A FAIL, missing platform, unavailable staging environment or NOT RUN remains an open acceptance item; report it explicitly. After testing, disable schedules, return the controller to read-only with autostart off, shut down disposable resources gracefully, revoke test credentials/webhooks and retain evidence and recovery copies according to the test owner's policy. Review production deployment separately; a live controller stop/reinstall may stop the game maps.
