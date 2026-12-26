# Configuration and security

The controller reads two files next to `controller.py` at startup.

- `controller.json`: instance configuration; use the provided example as a template.
- `api.key`: one Client API token; store securely, never commit it.

| Setting | Default | Description |
| --- | --- | --- |
| panel_url | Required | HTTPS panel origin, no embedded credentials, query or path. |
| enabled | false | Gates all mutations. Status is available in test mode. |
| autostart | true | Start managed offline servers when the controller starts in live mode, unless a prior incomplete shutdown blocked it. |
| save_wait_seconds | 15 | 1–120 seconds after all save commands are accepted, before sending stop signals. |
| stop_timeout_seconds | 180 | 15–900 seconds to confirm a target server is offline. |
| max_parallel | 4 | 1–20 concurrent per-server requests. |
| servers | Required | Mapping of unique lowercase aliases to objects with an eight-character Pterodactyl identifier and non-empty single-line save_command (default saveworld). |

For ARK the command is `saveworld`. For another game, use a command supported by its console and independently verify that game's save and stop semantics. The controller does not translate console commands.

### Permissions

The token should belong to a dedicated non-admin user with access only to selected servers. Control → Start, Stop and Console are sufficient for the implemented workflow. Console permission allows arbitrary game console commands on the allowed servers, not just saving; a stolen token is therefore sensitive. The controller's interface is not a security boundary. Do not grant the service account access to unrelated servers, filesystem, startup variables, users, backups, databases or allocations.

TLS verification is left enabled. API redirects are rejected to prevent leaking the token. No credential appears in the Egg JSON or startup command. Use filesystem permissions 0600 for api.key and a secure backup strategy; the standard Pterodactyl backup exclusion is not an absolute guarantee for every backup mechanism. Revoke and replace compromised keys through the service account.

### Incomplete shutdown guard

When the panel sends `shutdown`, live mode creates the marker `.shutdown-incomplete` before the stop sequence. It is removed only after a successful stop sequence. After failure or interruption, the marker blocks automatic start on the next controller launch. Examine the map states and logs, then explicitly issue `start all` when appropriate. A successful explicit start-all clears the marker.

A Pterodactyl container marked running means only the controller process is running. It does not imply game readiness.
