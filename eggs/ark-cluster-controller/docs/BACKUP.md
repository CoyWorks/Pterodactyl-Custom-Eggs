# Backup bridge

This is the method with a service on the node. Most installations can use the simpler [backups of the panel](PANEL_BACKUPS.md) instead.

The optional node-side bridge provides on-demand verified archives and restore-point inventory without giving the controller Docker, root, SSH, server filesystem access or arbitrary command execution. Existing save watchers, retention and restore scripts remain independent and are not modified or replaced by this Egg.

## Host preparation (Linux/Wings)

1. Review `backup/config.example.json` and `backup/ark-backup-bridge.service`. Create a dedicated non-root system user/group `arkbackup`; install `backup/backup_bridge.py` and `app/ark_integrations.py` together under `/opt/ark-backup-bridge/`, owned by root and not writable by the service. Install the example config as `/etc/ark-backup-bridge/config.json`; populate the true map aliases, eight-character panel IDs, full UUID save paths, world filenames and exact cluster subdirectory. Do not select parent directories containing unrelated servers. Use the same aliases/IDs in the controller. Before every backup the controller asks the bridge which server a name stands for, and refuses when the ID differs.
2. Create directories `/var/lib/ark-backup-bridge/{requests,responses}` and `/var/backups/ark/controller-restore-points`. Give the service user read/traverse ACLs on the specific configured save and cluster directories (including future save files), not write access. Output must be private and writable only by the service. Keep config and keys private, readable by the service.
3. Identify the controller container's real UID/GID. Use a shared group for **only the spool**: owner arkbackup, group matching the controller GID, mode 0750 for spool root, 2770 for requests, 2750 for responses. The setgid bit keeps request/response group ownership consistent. Ensure both the container and service have the required access; do not make anything world-writable. If configured differently, adapt systemd ReadWritePaths.
4. Generate a high-entropy secret (e.g. `openssl rand -hex 32`) securely and provision the identical value in host `/etc/ark-backup-bridge/backup.key` and controller `secrets/backup.key`, mode 0600 and owned by the process reading it. For coordinated snapshots, configure a separate non-admin panel Client API account with read access to each allowlisted map's resources; store its token in host `panel-read.key`, not in the container. Use HTTPS with valid TLS.
5. On Wings, allow only the spool source directory and create a writable Pterodactyl mount /var/lib/ark-backup-bridge → /ark-backup-bridge. Attach **only** to the controller, not the game maps. Do not mount the game saves or backup destination. Restarting Wings or recreating a container may be required: plan a maintenance window. Verify shared read/write permissions using the service and container identities.
6. Install the systemd unit under /etc/systemd/system, run `systemctl daemon-reload`, then `systemctl enable --now ark-backup-bridge.service`. Inspect the service and ensure source files and output are accessible. No game restart is performed by the bridge.

## Controller settings

```json
{
  "enabled": true,
  "policy": "required",
  "spool_path": "/ark-backup-bridge",
  "timeout_seconds": 180,
  "coordinated_restart": false
}
```

This is the value of the `backup` config section. Start with `policy: "off"`, verify `backup status` and a test `backup all` in staging, then enable required pre-stop backups. `best-effort` logs a failure but permits the stop; `required` aborts before stopping on failure. Set the panel's controller shutdown timeout to cover saves, backup timeout and target shutdowns; otherwise use explicit console operations first. Requests are authenticated, scoped, bounded and do not replay a claimed request. A timed-out request may still finish on the host. A late result does not authorize an aborted stop. After a successful required backup or any best-effort backup attempt, the controller repeats confirmed SaveWorld on all selected running maps and rechecks player presence before stopping. The pre-stop archive reflects the earlier save, not the final one; use a coordinated offline archive for a later full-cluster restore point. Size the shutdown timeout for both saves.

## Restore point types

- `backup all`, `backup island`: SaveWorld on running maps, wait, then archive the current world, player/tribe files and (for the full roster) cluster contents. Running-map world mtime must be at least the SaveWorld request timestamp. Source inventory/stamps must settle before capture and remain stable during verification. The host verifies archive contents and stores SHA-256 metadata. **Independent snapshots are not an atomic rollback across maps and transfers**, even when all maps are selected.
- `coordinated_restart: true`: after a successful full-roster restart stop phase, capture all maps and cluster while independently checking every host-configured map is offline before and after the archive. Failure leaves maps offline. All configured maps are included in the archive, including disabled maps and maps excluded by a scheduled restart because they were already offline. Unselected maps must be confirmed offline before any new stop signals; otherwise the restart is refused and a `backup_failed` event is emitted. Only selected maps receive power actions. The bridge independently checks the full roster before and after archive creation. Never power maps on independently during this phase.
- `backup status`: shows recent archives, scope and checksum verification results. Retention is per map selection/mode/cluster scope, default 25. Monitor actual disk usage; this is not an off-host backup.

## Restore (host administrator only)

No automatic restore is exposed. Verify the archive SHA-256 against its sidecar, inspect archive member paths and contents, and extract to an isolated staging directory. Archive layout is `maps/ALIAS/...` and optionally `cluster/...`. Do not extract straight into a live server or overwrite the cluster. Stop affected maps, stop all transfer participants for a coordinated restore, preserve current saves and cluster separately, verify ownership and choose the matching restore point. Restore world/player/tribe and transfer data as one maintenance operation when using a coordinated bundle. Test the procedure on a disposable cluster first. The legacy watcher restore CLI is not a reader for these new bundles; keep using it for its own existing restore points. A checksum validates bytes, not gameplay consistency or recoverability.

`backup status` includes up to 20 recent bridge restore points and up to 20 observed retention scopes, with a verified count, configured retention and newest verified timestamp per scope. The controller also displays the last actual check time. `backup verify` explicitly bypasses all cached checks for the same inventory. The service logs generic request failure classes in its systemd journal; check the journal, permissions, source mtimes and output capacity on the host. A missing scope means no bridge snapshot has yet been reported for it. Watcher status is separate, as described below.

For controller-side [SaveWorld verification](SAVE_VERIFICATION.md), the bridge also exposes authenticated `world_stat` for a single allowlisted map. It returns the exact configured world-file metadata, not content. Upgrade the bridge script and adjacent integration module before selecting this backend. No change to existing watchers or their restore points is required.

## Verification cache and watcher visibility

The bridge caches positive archive verification results in RAM only (up to 4096 entries). A cache hit requires unchanged inode/device, size, mode, mtime and ctime of both archive and sidecar, plus the same verification identity. Changed or missing files are rechecked or marked invalid; no failed verification is cached. Cache hits retain the timestamp of the actual check. Cold scans after a bridge restart still read archive bytes, and retention still enumerates metadata in the output directory, but only hashes archives in the affected scope. `backup verify` intentionally re-reads all configured stores, can detect otherwise unobservable corruption such as bit rot, and can take longer than the normal backup timeout; run it during a maintenance window, not in parallel with a save. Always freshly verify archives before restore. The single-threaded bridge cannot answer other requests while a scan runs. A cached positive result cannot detect corruption without an observable metadata change, so do not equate retention counts with a fresh disk scrub.

### Synthetic benchmark

Reproduce locally from the Egg directory with `python tests/benchmark_backup.py --archives 6 --world-mib 36`. A Windows developer run using six 36 MiB incompressible synthetic worlds (216.07 MiB compressed total, configured quiet wait disabled) measured warm status 0.008 s, forced verification 0.164 s and cold status 0.1567 s; snapshots ranged from 0.9784 to 1.0059 s. These are local observations, not Node1 disk performance or a guarantee with larger rosters. Real ASE saves, watcher cold scans and retention near capacity should be measured in staging.

To expose existing automatic world and CrossARK backups, optionally add to the host bridge configuration (not the controller configuration):

```json
{
  "watcher_archives": {
    "maps": {
      "island": {"directory": "/var/backups/ark-watchers/island", "retain": 25},
      "ragnarok": {"directory": "/var/backups/ark-watchers/ragnarok", "retain": 25}
    },
    "cluster": {"directory": "/var/backups/ark-watchers/cluster", "retain": 25}
  }
}
```

Merge this section into the existing host config, adapting exact directories and configured retention to the existing watcher services. Install the supplied `backup/host_tools/ark_archive.py` as `host_tools/ark_archive.py` alongside the installed `backup_bridge.py`, root-owned and non-writable by the service. Give the bridge user read/traverse ACLs only on the exact watcher directories and future files. Do not mount them into the controller. Restart only the bridge service after updating its scripts/config; existing watcher services and restore scripts need no changes. Omit unused map aliases or use `cluster: null`; an inaccessible configured store is reported unavailable.

Each watcher row reports SHA-256-verified and legacy gzip CRC/tar-validated counts separately, invalid archives, configured retention, and newest valid filename timestamp (world source timestamp for map watchers; capture timestamp for the cluster watcher) and last check time. An absent checksum sidecar means legacy CRC, not cryptographic verification. This is read-only status, not a second retention process: watcher archives are never used to satisfy mandatory backups, never pruned by the bridge and never presented as coordinated recovery points. No host paths or member names are sent to the controller.

## Standalone host watchers and restore tools

See [host backup tools](../backup/host_tools/README.md) for generalized per-map and CrossARK watchers supporting the legacy archive format, a deliberate offline world-only restore CLI, and verified staging of full-roster coordinated bridge bundles. These host tools are separate from the controller Egg and do not replace existing installations automatically. Coordinated bundle application remains a deliberate manual admin operation; validate using disposable ARK maps.
