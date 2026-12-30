# v1.0 architecture and issue implementation contract

**Status: target architecture.** Preserve v0.5.0 source and runtime compatibility until separately tested. No automatic changes to Pterodactyl nodes/maps are part of the planning stage.

## Runtime boundaries

```text
Web UI / CLI / approved Discord commands
           |
Authentication + authorization + request validation
           |
Python operation coordinator (durable state, locking, audit, policies)
   |              |                     |
Pterodactyl     ARK RCON             Scoped host bridge
(Client API)    (game commands)      (filesystem-only allowed actions)
   |              |                     |
Panel/Wings     ASE maps              Snapshot/transfer storage
```

The Pterodactyl Client API manages power, resources and permitted server functions. Do not assume it exposes administrative provisioning, arbitrary host filesystem actions, or all startup allocations. Treat privileged Application API operations as a separately authorized adapter with separate credentials and opt-in functionality, never a hidden escalation.

## Provider and capability design

Create a narrow typed interface covering inventory, resource status, power request and observation, permitted file metadata and server capabilities. Each capability reports supported/unsupported explicitly. Keep RCON, host-filesystem, backup storage and Workshop/Steam interfaces separate from provider mechanics. A Docker backend is a possible **future** capability only.

## Operation model

States: requested → preflight → waiting-for-players/transfer → save-verified → optional verified safety-backup → applying → verifying → succeeded/failed/needs-manual-recovery. Only execute applicable stages; record why skipped stages do not apply. Persist IDs, actor/source, target snapshot, timestamps, state, policy, attempts, remote observations, failures and next action. Use idempotent reconciliation after restart. Never re-send a stop/restore from a stale job just because a worker restarted. Cross-process host/bridge resource locking needs a separate design from in-process locks.

## Data categories

- **Secrets**: tokens, RCON passwords, web credentials, Discord webhooks; never in database events, config examples or HTTP assets.
- **Configuration**: validated, versioned, atomic writes with backup and compatibility migration.
- **Observed state**: timestamp, provenance, freshness and confidence; stale is not safe.
- **Jobs/audit**: durable append-only outcome history with bounded retention, redaction and role boundaries.
- **Save manifests**: map/cluster roster, source/creation times, hashes, included files, format/version, consistency level, verified status.
- **Mod inventory**: numeric Workshop IDs, order, per-map desired/observed status, manifest hash, last applied version.

## Feature PR requirements

Every feature issue should include: current baseline, objective and user workflow, functional spec, failure/permission boundaries, dependency and data/schema changes, acceptance tests using fake APIs and disposable live ASE maps, docs, and definition of done. Small vertical PRs preferred (contract → read-only API → dashboard → write actions → staging).

## Release gates

Run the existing unittest suite and `build_egg.py --check` for every PR; review packaging/security migration separately; use disposable staging with Steam/Epic clients where the feature relies on player presence; perform actual restore drills before claiming disaster-recovery readiness. Preserve explicit opt-in and read-only safety defaults. Full v1.0.0 requires all relevant acceptance gates or prominently disclosed exclusions.
