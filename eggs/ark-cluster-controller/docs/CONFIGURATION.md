# Configuration and security

The controller reads these files at startup. Configuration is in `config/`, keys are in `secrets/` and files that the controller maintains itself are in `data/`. Files of 0.5.0 and older in the server root are moved there automatically; see [Upgrading](UPGRADING.md#layout-change-in-060).

- `config/controller.json`: instance configuration; use the provided example as a template.
- `secrets/api.key`: one Client API token; store securely, never commit it.
- `secrets/rcon.ALIAS.key`: per-map RCON password file; see [Direct RCON saves](RCON.md).

| Setting | Default | Description |
| --- | --- | --- |
| panel_url | Required | HTTPS panel origin, no embedded credentials, query or path. |
| enabled | false | Gates game mutations. Status and local roster editing are available in test mode. |
| autostart | true | Start managed offline servers when the controller starts in live mode, unless a prior incomplete shutdown blocked it. A map that an operator or schedule stopped earlier stays offline; see [Remembered state](MAINTENANCE.md#remembered-state-and-interruptions). |
| update_check | true | Check GitHub once a day for a newer version. |
| discovery | true | Compare the panel with the configured maps every 15 minutes and report new servers and cluster problems; read-only. See [Discovery](DISCOVERY.md). |
| save_wait_seconds | 15 | 1–120 seconds after all SaveWorld confirmation replies, before sending stop signals. |
| rcon_timeout_seconds | 60 | 1–180 seconds for one authenticated SaveWorld TCP session. |
| stop_timeout_seconds | 180 | 15–900 seconds to confirm a target server is offline. |
| max_parallel | 4 | 1–20 concurrent per-server requests. |
| servers | Required | Mapping of unique lowercase aliases to objects with an eight-character Pterodactyl identifier and optional non-empty single-line save_command (default saveworld). |
| groups | {} | Named lists of existing aliases. Names must not collide with maps or all. |

Each map optionally has `enabled` (defaults to true for v0.1 configurations). Disabled maps remain visible to status but are excluded from all game actions, including controller autostart and shutdown. Changing a roster entry never sends a power or game command. Optional `query_host` + `query_port` and `rcon_host` + `rcon_port` pairs store endpoint metadata. RCON host/port are required for an enabled, running map to save. Health monitoring uses the optional query endpoint when enabled. Place no secrets in these fields.

## Runtime configuration

Use the [console commands](COMMANDS.md) to edit the map roster or groups. New or newly enabled servers are checked via the Client API resource endpoint; this confirms resource access, not game readiness or write permissions. A failed check rejects the edit. Disabling/removing an existing map does not require it to be reachable. Before removing a map, remove it from any named groups.

Console edits use atomic replacement and store the last active configuration in `config/controller.json.previous`. This backup is configuration only, not a world backup. Changes wait for any active cluster operation to finish. Run one controller process per configuration file; do not edit the file concurrently with console management. If the file changed on disk, console writes refuse to overwrite it until a valid `config reload`. Invalid reloads retain the running configuration. Restore the previous file manually if necessary, then reload. Reload does not start/stop maps or run autostart. Changing panel_url requires a controlled controller restart/reconfiguration, not live reload.

For ARK SE the required save command is `saveworld` (case insensitive). Missing RCON configuration, authentication errors or missing World Saved replies fail closed. There is no console fallback.

### Permissions

The token should belong to a dedicated non-admin user with access only to selected servers. Control → Start and Stop plus resource access are required; the controller no longer uses Console permission for SaveWorld. Console permission allows arbitrary game console commands on the allowed servers, not just saving; a stolen token is therefore sensitive. The controller's interface is not a security boundary. Do not grant the service account access to unrelated servers, filesystem, startup variables, users, backups, databases or allocations.

TLS verification is left enabled. API redirects are rejected to prevent leaking the token. No credential appears in the Egg JSON or startup command. Use filesystem permissions 0600 for api.key and a secure backup strategy; the standard Pterodactyl backup exclusion is not an absolute guarantee for every backup mechanism. Revoke and replace compromised keys through the service account.

### Incomplete shutdown guard

When the panel sends `shutdown`, live mode creates the marker `.shutdown-incomplete` before the stop sequence. It is removed only after a successful stop sequence. After failure or interruption, the marker blocks automatic start on the next controller launch. Examine the map states and logs, then explicitly issue `start all` when appropriate. A successful explicit start-all clears the marker.

A Pterodactyl container marked running means only the controller process is running. It does not imply game readiness.

## Health monitoring

The optional `health` object enables read-only monitoring and controls intervals, timeouts, thresholds and startup grace. See [Health Monitoring](HEALTH.md) for all settings and query-port requirements. Existing configurations default to monitoring disabled.

## Optional maintenance features (0.3.0-dev)

The `players`, `scheduler`, `backup` and `discord` sections are optional and disabled by default. See the [example configuration](../controller.example.json), [maintenance policy and schedules](MAINTENANCE.md), [backup bridge](BACKUP.md) and [Discord notification setup](DISCORD.md). Credentials remain in protected key files rather than JSON. Enable only after verifying fresh RCON and staging behavior.

## Per-map SaveWorld file verification

Each server entry can set `game_settings` to `read` to compare its game settings with other maps, or to `write` to change them as well; the default is `off`. See [Game settings](GAME_SETTINGS.md).

Each server entry can set `crash_restart` to `on` to start the map again after a crash, with a limit; the default is `off`. It needs `health.enabled`. See [Crashes](HEALTH.md#crashes). `sleep_after_minutes` stops the map when nobody plays; see [Sleep when empty](SLEEP.md).

`players.track` and `players.join_hint` remember visits and send a hint; see [Players](PLAYERS.md#survivors-and-visits). `mod_check` tells about updated mods; see [Mods](MODS.md). `mod_list` is the list of the Mods page. `game_check` does the same for the ARK server; see [Game updates](GAME_UPDATES.md). All of them are `false` by default and can be changed in the dashboard.

Each server entry can optionally include `save_verification` (disabled by default). See [Save verification](SAVE_VERIFICATION.md) for backend permissions, timeouts and example paths. Configure via JSON and `config reload`.

## Update check

`update_check` (default `true`) looks for a newer controller release on GitHub shortly after the start and then once a day. A newer version is reported in the console, on the web dashboard and as the `update_available` event. Nothing is downloaded or installed; see [Updating](INSTALLATION.md#updating).

The request goes to `api.github.com` and contains no configuration, map names or keys. GitHub sees the public IP address of the node and the controller version. Set `update_check` to `false` and run `config reload` to stop it. `update check` in the console always checks on request. A stable version reports only stable releases; a release candidate also reports newer candidates.
