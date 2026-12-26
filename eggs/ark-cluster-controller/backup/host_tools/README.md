# Standalone ARK SE host backup tools

These tools generalize the earlier world/cluster watchers and world-only restore workflow. They are **host-only** and are not installed inside the Pterodactyl controller Egg. They do not issue RCON commands, game start/stop signals, or automatically restore anything. Existing watcher archives and the controller backup bridge remain separate. Use Python 3.12+ on Linux/Wings.

## Install on a new test host first

1. Create a dedicated non-root system account/group `arkbackup` (reuse the bridge's account only if appropriate).
2. As an administrator, copy the Python files in this directory into `/opt/ark-host-tools/`, root-owned and not writable by the watcher. Copy `host.example.json` to `/etc/ark-host-tools/host.json` and replace every example value. Configure **every** map in the CrossARK cluster, using full Docker/Pterodactyl UUIDs and the exact active world filenames. Keep the config root-owned, readable by the service (e.g. root:arkbackup 0640).
3. Create each configured backup directory (the default example is `/var/backups/ark-watchers/ALIAS`, including `cluster`) owned by arkbackup, mode 0700. Give the service read/traverse ACLs to the specific save/transfer directories, including new files created by the game. Do not mount game directories into the controller. Never grant the watcher Docker socket or root access.
4. Copy `ark-watch@.service` to `/etc/systemd/system/`. If using custom backup paths, set an instance-specific systemd drop-in to reset and replace ReadWritePaths with the exact configured directory. The destination must never overlap a live save source, other archive directory, or bridge backup storage.
5. For restores only: provision a separate root-owned, mode-0600 Client API key file as configured by `panel_key_file`. The service account needs read access to map detail/resources for all maps, not power rights. Keep the key unreadable by the watcher. Use HTTPS with valid TLS.
6. Start the new service instances only after verifying paths and read permissions. Example:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ark-watch@island.service ark-watch@ragnarok.service ark-watch@cluster.service
sudo journalctl -u ark-watch@island.service -u ark-watch@cluster.service -n 40 --no-pager
```

The watchdog observes changes, waits for a quiet inventory and (for map saves) a minimum world-file age; it archives only the current world, relevant sidecars, profiles and tribes. Transfer storage is watched independently, including an empty cluster. The default retention is 25 verified restore points per scope. The archive is verified against the source hashes and inventory; a SHA-256 sidecar is published with each new archive. A failed/partial/corrupt archive cannot evict a valid point. Corrupt archives and orphaned checksum sidecars are preserved for investigation; do not silently delete them. The world archive naming and root-level members match the previous watcher; a pre-existing archive lacking a sidecar is identified as legacy CRC verification, not equivalent to a new checksum. Originals are not modified by the watcher.

## Existing installations and migration

Do not overwrite the old scripts, config or units. Initially install in separate directories and run on disposable sources. To use retained legacy archives for restoration, copy them into the corresponding new map backup directory with correct ownership (or point the new restore config at a verified copy). Inspect with `list`. Ensure ample free disk space. Keep the originals and explicitly choose whether/when to switch watchers; do not run two watchers against the same archive directory. If migrating an existing archive directory intentionally, stop the old watcher first, preserve it and verify ownership/permissions before enabling the new watcher. Retention will apply to recognized, valid old archives in the configured directory after a new successful archive. No installer automatically changes old units or moves data.

## Read-only inventory and deliberate world-only rollback

```bash
sudo python3 /opt/ark-host-tools/ark_restore.py --config /etc/ark-host-tools/host.json list --map island
sudo python3 /opt/ark-host-tools/ark_restore.py --config /etc/ark-host-tools/host.json check-offline
```

Before restoring, stop the controller/scheduler, disable independent power automation, stop every cluster map gracefully and stop all watchers for the affected directory. Keep maps offline for the entire procedure; no lock protects against an external Panel user manually starting a server. Verify full UUIDs, active world path and restore-point timestamp. The tool checks all configured maps through Docker and authenticated Panel API before and again immediately before replacement; no Docker-only bypass and no automatic restart are provided.

```bash
sudo python3 /opt/ark-host-tools/ark_restore.py --config /etc/ark-host-tools/host.json restore-world --map island --minutes-ago 30
```

Or use `--archive EXACT_FILENAME.tar.gz` instead of minutes. Time-based selection chooses the latest available save at or before the requested UTC cutoff. The command displays the current world and selected point, requires typing `RESTORE island`, locks the watcher archive directory, verifies the archive, stages only the exact root-level world file, preserves its owner/mode, hard-links the previous world as a timestamped `.bak` and atomically replaces the live world path. It refuses to overwrite a world when active or archived WAL/journal sidecars are present. Profiles, tribes, other maps and transfer data are **not** rolled back. This can duplicate or lose items/dinos and is not coordinated rollback. Keep the original .bak, test and verify saves, then manually restart appropriate watchers/maps.

If the restore fails, leave the cluster offline. Inspect the error, original file(s) and any safety copy. A retained original world is not itself a full cluster backup.

## Coordinated bridge bundle staging

```bash
sudo python3 /opt/ark-host-tools/ark_restore.py --config /etc/ark-host-tools/host.json stage-coordinated \
  --archive EXACT_BRIDGE_FILENAME.tar.gz --destination /var/tmp/ark-restore-drill
```

The destination must be a new directory outside every configured live and backup directory. The tool requires a matching SHA-256 sidecar, coordinated mode, full configured roster and included cluster storage. It validates each member, rejects unsafe paths/links/duplicates and stages the data with a completion marker `.verified-bundle.json`. This is a **staging-only** command; it deliberately does not apply the bundle or stop/start maps. Incomplete staging is retained without a completion marker. Use a disposable cluster to validate the extracted files and the manual coordinated recovery workflow in [Backup documentation](../../docs/BACKUP.md). A coordinated restore must replace all matching map and transfer data together during a maintenance window, preserve an independent safety copy of all current data, restore ownership, and be validated before any map starts. Never apply independent archives as a coordinated bundle.

## Tests and limitations

Regression tests use temporary disposable saves and simulated Docker/Panel states. They exercise quiet-window behavior, legacy format, checksums/retention, atomic world restoration, offline rechecks and safe coordinated staging. Real Linux permissions/systemd, actual ARK loading of restored saves and a full coordinated restore drill remain necessary before production adoption.
