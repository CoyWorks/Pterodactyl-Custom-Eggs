# Runtime file placement and migration design for v1.0

**Status: design proposal only. No files have been moved.** This document describes the existing v0.5.0 on-disk contract and a staged upgrade path. Pterodactyl remains the source of server and file access.

## Current behavior (verified in source)

- `build_egg.py` bundles eight flat modules: `controller.py`, `ark_maintenance.py`, `ark_integrations.py`, `ark_save_verification.py`, `ark_setup.py`, `ark_updates.py`, `ark_web.py`, `ark_web_assets.py`; the egg runs `python3 -u /home/container/controller.py`.
- `install.sh` copies/backs up flat module files into `/mnt/server`, keeps `controller.json` in the same root, and backs changed modules up as `*.pre-install.*.bak`. The current `MODULES` manifest and staging logic assume simple basenames: moving directories blindly breaks installation.
- `controller.py` uses `ROOT = Path(__file__).resolve().parent`; it reads `controller.json`, `api.key`, `scheduler-state.json` and per-map `rcon.ALIAS.key` from that root.
- `ark_setup.py` handles `webui.key`, `webui.json`, `controller.json.previous`, `backup.key` and `discord.*.key` in that root. `ark_web.py` uses the same root to load UI settings and credentials.
- `ark_web_assets.py` contains embedded HTML/CSS/JavaScript strings; there is no separate runtime `web/` directory.
- `.pteroignore` currently excludes root secret key patterns. `.gitignore` excludes root secrets, config and scheduler state. Neither makes a secret magically secure against every backup/file access method.
- Host-side backup tools and the authenticated bridge are **separate from the controller egg** and have their own configuration and permissions. Do not mix host files into the Pterodactyl runtime.

## Proposed runtime layout

```text
/home/container/                  # Pterodactyl server root, still visible under Files
  controller.py                   # tiny backward-compatible bootstrap / stop entrypoint
  app/
    __init__.py
    core/                         # orchestration, state machine, policies, events
    adapters/
      pterodactyl.py              # Client API provider
      rcon.py
      backup_bridge.py
    cluster/                      # discovery, profiles, transfer safety
    backups/
    mods/
    scheduling/
    web/
      server.py                    # API/auth routes
      static/
        index.html
        app.js
        style.css
  config/
    controller.json              # nonsecret instance settings
    webui.json                   # listener, origin, allowed proxies
  secrets/
    api.key
    backup.key
    webui.key
    rcon.ALIAS.key
    discord.NAME.key
  data/
    controller.sqlite3            # persistent operations, audits and map registry
    scheduler-state.json          # legacy until migrated
    controller.json.previous      # legacy until migrated
    runtime/                      # update prepare / safety markers
  logs/                           # optional local rotated diagnostic output
  backups/
    pre-migration/                # protected local config snapshots, not game worlds
```

**Important:** The actual paths may change after design review. Runtime secrets remain **separate from public web static assets**. The controller's web UI is served through its existing authenticated HTTP interface (and an HTTPS reverse proxy); moving web assets does not mean making `secrets/` web-accessible.

## Source repository layout (not necessarily identical to runtime)

```text
eggs/ark-cluster-controller/
  controller.py                  # compatibility bootstrap
  ark_*.py                       # legacy modules during migration; progressively removed
  src/ark_cluster_controller/
    core/
    providers/
    cluster/
    backups/
    mods/
    web/
      static/
  packaging/
    install.sh
    build_egg.py
  examples/
  docs/
  tests/
  backup/                         # existing host bridge/tools, remain independent
```

A package namespace avoids broad, fragile `sys.path` tricks. Design source-to-runtime mapping in a manifest rather than relying on basename-only `MODULES`. Preserve the existing egg's startup path until a planned versioned migration.

## Migration protocol

1. **Inventory** read/write points and imports; list every secret, mutable state file, startup command and Pterodactyl backup exclusion.
2. **Choose canonical paths** and a shared resolver; support legacy root paths with explicit precedence. On conflicting copies, stop and request repair rather than silently choose.
3. **Implement and test installer changes**: staging directories, atomic replacement of code per version, path traversal checks, rollback on partial failure, and only intended permissions. Do not use wildcard module staging paths containing `/` as in the old installer.
4. **Prepare on-disk migration** with `update prepare`; take an integrity-verified local safety copy. Create target directories with restrictive modes. Stage migration and fsync where practical.
5. **Move secrets safely** to `secrets/`, set restrictive owner/mode and protect against symlinks. Do not log secret contents. Update `.pteroignore`, gitignore, example docs and backup advice. Do **not** auto-delete old secret copies before confirming target integrity.
6. **Move mutable state** (scheduler, update markers and later SQLite). Use idempotent migrations with an explicit schema version, one writer and verified recovery after restart.
7. **Separate web assets** from Python code and serve only allowlisted static files. Reject path traversal, directory listing and public reads of `config/`, `data/`, `secrets/`.
8. **Update tests and docs** covering fresh install, v0.5.0 upgrade, partial migration retry, broken permissions, downgrade expectations, `update prepare` and direct Panel operations. Test on a disposable controller.
9. **Remove compatibility files** only after a supported deprecation period and explicit validation. Never delete user configuration or secrets during reinstall.

## File ownership and permissions

| Path | Writer | Reader | Policy |
| --- | --- | --- | --- |
| `app/` | release installer | controller process | immutable per release, no user secrets |
| `config/` | setup/operator/controller config command | controller | not served via HTTP; secure backups |
| `secrets/` | setup/operator | only controller | 0700 directory, 0600 files, symlink rejection |
| `data/` | controller | controller | private, persistent across reinstall |
| `app/web/static/` | release installer | authenticated web routes | public assets only, zero secrets |
| host `backup/` watchers | scoped host service | host/bridge | separate trust boundary, no root access from controller |

Do not assume Pterodactyl's file manager or backup archive protects secrets from the Panel server owner: users with sufficient Panel permissions may still read them. Define exact backup exclusions and restore instructions.

## Explicit non-goals for the migration

- No Docker migration, no auto deployment to live maps, no move of actual `.ark` saves or CrossARK mount.
- No new application framework required; keep Python standard library unless a particular feature justifies a dependency.
- No unconditional decryption/rotation of existing user keys; no deletion of `*.pre-install.*.bak` without a documented retention/migration decision.
- No public unauthenticated static directory or exposing secrets through web routes.

## Required tests

Fresh install; clean upgrade from v0.5.0; upgrade with disabled web UI; keys in old root; missing key; symlinked key; interrupted migration; repeated migration; old and new config conflicts; permissions and file manager; installer partial failure; downgrade documented; CLI/web/Discord/backup bridge all operate after relocation; controller shutdown with running game maps remains safe.
