# ARK Cluster Controller — roadmap to 1.0

Status: **proposed roadmap**, not an implementation claim. Baseline: **v0.5.0 stable**. Keep the existing Pterodactyl Client API, private RCON, read-only defaults, host backup bridge and standard-library Python implementation. The v0.5.0 release remains available and untouched while development proceeds by reviewed PRs.

## Product contract

- **Pterodactyl is the source of truth** for server IDs, allocations, startup settings, power controls, console, file access and per-server schedules/backups. Controller state is reconciled with direct Panel changes; the controller does not create a competing control plane.
- **The controller owns orchestration**: cluster awareness, safe save/stop/restart, monitoring, mod policies, operations journal, backups, transfers, player-aware scheduling and audited access.
- **Fail closed on unknown safety-critical state** (players, SaveWorld verification, backups, transfer state, permissions). Never infer readiness from mere container power state.
- **No root or Docker socket in the controller egg**. Keep host filesystem access behind a scoped bridge/agent, with explicit allowed operations and paths.
- **No automatic production migrations or destructive restore tests**. Preserve runtime config and secrets on all upgrades.
- Build the initial provider interface around Pterodactyl. Docker may become a future provider; it is **not** a migration requirement.

## Releases

Work follows the [GitHub milestones](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/milestones), which show the current status and the acceptance gate of each version. Finished issues are merged to `main` one set at a time; each set must be usable and safe on its own. The maintainer publishes a release candidate whenever an update is ready to be tested, and the stable version when the milestone is complete.

| Version | Phases | Outcome |
| --- | --- | --- |
| 0.6.x | 0 and 1 | A safe foundation, plus more insight: status, history, discovery and cluster checks |
| 0.7.x | 2 | Game settings and profiles from the dashboard, crash recovery, transfer checks |
| 0.8.x | 3 | Verified backups that can be restored, checked and cleaned up |
| 0.9.x | 4 and 5 | Mods, game updates, players, schedules and roles |
| 0.10.x | 6 | Maps that sleep when empty, and backups outside the node |
| 1.0.0 | 7 | No new functions: a full review, tests of every risk on a test map, and two weeks of normal use |

### Steps for 0.6 (complete)

| Step | Content | Issues |
| --- | --- | --- |
| 1 | Baseline of existing functionality and the Status page (done) | #81, start of #33 |
| 2 | Preparing for new features: code and web files in `app/`, same start file (done) | #83, #85 |
| 3 | Configuration, secrets and data in their own folders, with a tested migration (done) | #84 |
| 4 | Desired map state and running operations survive a controller restart (done) | #82 |
| 5 | Lasting history of actions and alerts (done) | #65 |
| 6 | Recognize new maps and validate the cluster (done) | #54, #59, rest of #33  |

### Steps for 0.7

1. Read and compare game settings across maps, without write access (#95). Done.
2. Change settings with a preview, a checked copy and a planned restart (#95). Done.
3. Reusable profiles (#61). Done.
4. Crash detection with a limited automatic start (#56). Done.
5. Countdown for stop and restart in the dashboard (#55). Done.
6. One player list for all maps (#116). Done.

### Steps for 0.8

1. World backups with the panel: make, check, lock and restore, and clean up old ones (#66, #67, #68). Done.
2. A restore on a real map, checked in the game (#5, #13).

### Steps for 0.9

1. Schedules and modes in the dashboard (#78). Done.
2. Game updates: which maps run an old version, and a restart only when needed (#74). Done.
3. One mod list for all maps, with a preview and a backup before a mod is removed (#71, #73). Done.
4. More dashboard users with their own rights (#79). Done.
5. Player check, countdown and join page, checked in the game (#3, #29, #112).

### Steps for 0.10

1. Maps that sleep when nobody plays (#58). Done.
2. Backups outside the node, and restoring from them (#69). Done.

### Steps for 1.0

1. Review all code for security and reliability, and remove what is not needed.
2. Test list for a map that may break: new installation, upgrade, panel or RCON that fails, failed save, full restore (#86).
3. Two weeks of normal use with the release candidate.

### Parked

Not planned for a version, but kept open with the label `parked`:

- #62 transfer checks: the shared folder is most likely not visible through the panel, and a normal stop is already refused while players are online. Look again with the backups of 0.8.
- #63 map switch workflow and #64 transfer tracking: the evidence cannot prove that a transfer finished.
- #75 mod removal impact analysis: much work for an uncertain result; a verified backup protects better.
- #77 commands from Discord: a second way to control the servers, which needs roles first.
- #80 other hosting platforms: only worth designing when a second platform is planned.

Merged: #57 map templates into #61, and #60 coordinated operations into #55. The phase epics #87–#94 were replaced by the milestones.

## Feature inventory

| Phase | Feature | Scope |
| --- | --- | --- |
| 1 | Map inventory and discovery | Discover accessible Panel servers, confirm ASE candidates, import opt-in, reconcile IDs and drift. |
| 1 | Unified cluster dashboard | Aggregate states, players, resources, save/backup freshness, operations, actions and errors. |
| 2 | Graceful map operations | State machine: preflight, players/transfers, RCON SaveWorld, stable file check, backup, Panel power, final readiness. |
| 2 | Crash detection and recovery | Classify intentional/offline/unresponsive, restart limits, backoff, persisted intent and alerting. |
| 2 | Map templates | Preview reusable per-map defaults and provisioning metadata; no blind mutation of Panel settings. |
| 6 | Map hibernation | Opt-in idle schedules and wake; live player and transfer checks before shutdown. |
| 1 | Cluster health validator | Validate IDs, CrossARK storage, ports, mounts, RCON/query, backup watchers and configuration drift. |
| 2 | Coordinated cluster operations | Ordered multi-map workflows, scoped locking, consistent outcomes, no unplanned peers. |
| 2 | Shared configuration profiles | Cluster defaults + per-map overrides, versioned diff and reconciliation. |
| 2 | Transfer safety checks | Shared-store access, recent writes, peer state and restore mismatch detection. |
| 6 | Map switch workflow | Prepare/wake destination, readiness check, transfer guidance, safe source shutdown. |
| 6 | Transfer activity tracking | Labelled events from filesystem/log/parser evidence with explicit confidence limitations. |
| 3 | Verified snapshot backups | Source metadata, positive save acknowledgement, stable file inspection, signed/checksummed manifest. |
| 3 | Safe restore workflow | Offline gates, pre-restore safety copy, staging, scope declaration, recovery validation. |
| 3 | Cluster-consistent recovery | Coordinated full roster + CrossARK snapshot/restore; do not claim hot snapshots atomic. |
| 3 | Retention policies | Per-scope count/age/space, protected minimum valid points and safe garbage collection. |
| 3 | Backup integrity checks | SHA-256, archive validation, cold verification, restore rehearsal and corruption alerts. |
| 3 | Offsite backups | Optional S3/OCI adapter, remote verification, encryption and retention boundaries. |
| 4 | Central mod inventory | Workshop IDs, order, local fingerprints, per-map state and policy drift. |
| 4 | Safe mod deployment | Stage, validate, backup, warn, stop, apply via scoped agent, restart, verify. |
| 4 | Mod version monitoring | Workshop metadata polling, cache/rate limits, pending updates and alerts. |
| 4 | Cluster-wide mod policies | Required/optional/map-specific mods and load-order policy with dry-run diff. |
| 4 | Game server update management | Detect build drift, maintenance, safe updates via supported Panel workflows. |
| 4 | Mod removal impact analysis | Offline save scanning where feasible; warn about items/dinos/structures and unknowns. |
| 5 | Player-aware maintenance | Fresh occupancy with Steam/Epic tests, bounded deferral, fail closed. |
| 5 | In-game warning sequences | Announced countdowns, cancellation, confirmation and RCON failure behavior. |
| 5 | Player activity dashboard | Aggregate sampled sessions, peak activity, retention/privacy. |
| 5 | Discord integration | Harden outgoing events; opt-in authenticated inbound read-only/approved commands. |
| 5 | Scheduled operating modes | Calendar windows, playtime/maintenance/vacation modes, deterministic precedence. |
| 5 | Role-based access | Viewer/operator/admin roles, per-map scopes, server-side enforcement. |
| 1/5 | Health alerts and audit log | Persist event and actor history, redaction, alert delivery, retention. |
| 7 | Hosting provider abstraction | Capability-based Pterodactyl adapter, game and host adapter boundaries; Docker later. |

## Shared acceptance criteria

1. Existing unit and integration tests remain green; `python3 build_egg.py --check` passes when packaging changes.
2. Test changes with **two disposable ASE maps** and a separate CrossARK transfer directory. Never mutate production worlds in a test.
3. Explicit operation IDs, source, requested target set, warnings, preflight outcomes, and final result; no tokens in logs.
4. Unknown/offline/unreachable are separate from empty/ready; enforce player and backup gates before destructive steps.
5. Users retain normal Panel controls. External Panel changes do not trigger surprise controller recovery.
6. Restart/reinstall of the controller must not unexpectedly stop maps. In-progress destructive actions are reconciled, not replayed.
7. For restore/update/mod changes: verify backup and document rollback, including cases where rollback is not technically guaranteed.
8. Update quickstart, config, upgrade and staging docs as features ship.
9. Keep partial experimental functionality explicitly labelled as such; features graduate only after live staging evidence.

## Related existing issues and stage gates

- #33 private dashboard, #13 SaveWorld file verification, #5 backup bridge/recovery, #3 player-aware maintenance, #29 forced warning countdowns, #23 save-to-stop persistence hazard.
- v0.5.0 staging acceptance evidence is not automatically inherited as v1.0 feature certification. Consult [STAGING_ACCEPTANCE.md](STAGING_ACCEPTANCE.md).
- See [STORAGE_LAYOUT.md](STORAGE_LAYOUT.md) for a dedicated migration design and [ARCHITECTURE_V1.md](ARCHITECTURE_V1.md) for module and provider boundaries.

## Project workflow

- One feature issue per capability. Every open issue is in a milestone or has the label `parked`.
- Each feature PR references its issue; scope implementation PRs narrowly, do not mix unrelated migrations.
- Prefer labels `enhancement`, `documentation`, `bug` already supported by the repository. Add phase/component labels only when created and agreed.
- Milestones correspond to the versions above. Close an issue only with a linked PR.
