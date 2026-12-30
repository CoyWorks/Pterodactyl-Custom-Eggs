# SaveWorld file verification (ARK SE)

File verification is an optional additional requirement for saves. Existing installations retain the direct RCON-only behavior until enabled. A positive RCON reply remains mandatory in either mode: an unrelated autosave cannot rescue a failed command.

## Configure each map

Edit the map's entry in `config/controller.json` (not the top-level object):

```json
{
  "id": "01234567",
  "rcon_host": "ark.example.invalid",
  "rcon_port": 27020,
  "save_verification": {
    "enabled": true,
    "method": "pterodactyl",
    "file": "ShooterGame/Saved/SavedArks/TheIsland.ark",
    "timeout_seconds": 120,
    "poll_interval_seconds": 2,
    "stable_seconds": 5
  }
}
```

For Ragnarok, use the actual active `Ragnarok.ark` path. Never point to dated automatic backups, player profiles, tribe files or a different map. Alternative save paths must be relative to the game server root, without traversal components. Reload using `config reload`. Use a staging map before enabling on production.

### Pterodactyl API backend

The controller requests the exact directory using the Client API `files/list` endpoint. Grant the dedicated controller account the minimum file listing/read permission needed on each selected map (typically `file.read`; confirm on your Panel version). This permission is not limited to one directory by the Panel and may expose more metadata or file content depending on its version. Do not grant write, SFTP, delete, archive or unnecessary read-content rights. The controller does not download the world.

A valid listing must provide a unique exact regular, non-symlink filename, positive size and timezone-aware `modified_at`. Pterodactyl may report only whole seconds; if an update cannot be distinguished from the baseline, verification fails rather than guessing. If your server's API cannot provide the necessary metadata, use the bridge backend.

### Authenticated backup bridge backend

For minimum permissions on the same Wings node, use `"method": "bridge"`, `backup.enabled: true`, and the protected spool/key configured in [BACKUP.md](BACKUP.md). The host bridge must be upgraded together with its adjacent `ark_integrations.py`. The bridge receives only an allowlisted alias through the authenticated `world_stat` action. It returns the configured server ID, filename, size, inode, mtime and ctime, not file contents or absolute host paths. The controller verifies the returned server ID and filename against the map configuration. The bridge method requires the standard `ShooterGame/Saved/SavedArks/<world>.ark` logical path; the host admin is responsible for matching the configured save directory to the actual live volume. No new Panel file permission is required for this method.

## Verification semantics

1. Read a valid baseline before sending SaveWorld.
2. Require the exact positive RCON reply. Never accept metadata after a failed RCON request.
3. Observe a strictly advancing source mtime (or on the bridge, a same-mtime replacement with a new inode and advancing ctime).
4. Require the same metadata on multiple observations spanning the configured stability interval. Any further change or retryable observation failure resets the window. Temporary Panel HTTP 404/408/429/5xx, connection errors and a missing exact file are retried until the deadline. The upgraded bridge explicitly marks a missing world file retryable; older bridge generic errors fail closed. Ambiguous files, symlinks, invalid data, mismatched identity, authentication failures and timestamp regression fail closed.
5. Report **SAVE VERIFIED** only after these checks. All selected running maps must pass before any stop signal, including when player-presence force is used.

The timeout starts after the RCON reply, with the baseline request and RCON deadline separately bounded. Polls use monotonic elapsed time and clamp request budgets; API/network implementation timeouts are not a hard real-time guarantee. Compare source timestamps against the source baseline, not the controller's clock. The initial `save_wait_seconds` delay and required backup policies still apply. If a pre-stop backup is attempted, a second confirmed save is required immediately afterwards with no additional backup or configured delay before the stop. Each save uses its own baseline and timeout. The verified source mtime is passed as the backup freshness lower bound. If a map is offline, normal stop/backup rules still apply.

`save-status all` displays the last attempt and last verified time for the current configuration during this controller process. `health all` includes the save verification summary when health monitoring is enabled. These are historical observations, not proof of the current file state, and are not persisted across restarts. Changed map configuration invalidates the displayed history.

Events: `save_rcon_confirmed`, `save_file_updated`, `save_verified`, `save_verification_failed`, `save_verification_timeout`. Add exact names or prefix filters to Discord destinations as desired.

**Limitations:** a successful RCON reply plus a fresh stable file is strong observational evidence, not proof that the command alone caused that specific write, that every byte is on durable media, or that all cluster data is transactionally consistent. An autosave can coincide with a command, coarse metadata may miss changes, and writes or player joins could occur after the final check. The normal graceful shutdown/save procedure and tested backups remain essential. Do not use this as a substitute for a coordinated offline restore point.

## Acceptance testing

Run `save island` and `save-status island` in a maintenance window, compare actual host mtimes and retry with another map. Test both successful saves and intentionally unavailable metadata on a disposable map; confirm stop/restart aborts before new stop signals. Verify actual world restore on a separate test environment before relying on backups.
