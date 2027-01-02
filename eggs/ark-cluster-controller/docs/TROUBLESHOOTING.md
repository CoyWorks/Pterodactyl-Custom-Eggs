# Troubleshooting

Run `check` first: it names most configuration problems.

| Symptom | Check |
| --- | --- |
| CONFIGURATION ERROR at start | `config/controller.json` is invalid. The message names the line; often a comma is missing or left over. |
| FILE LOCATION ERROR at start | `config`, `secrets` or `data` is not an ordinary folder, or cannot be written; see [Files](UPGRADING.md#files). |
| The controller shows example maps | `config/controller.json` was missing. See [Very old versions](UPGRADING.md#very-old-versions) if yours is in the server root. |
| API HTTP 401 | Key missing/revoked/invalid; verify it belongs to the dedicated Client API user. |
| API HTTP 403 | Subuser permission or key IP restriction. Confirm the account can access each target. |
| API HTTP 404 | Incorrect eight-character identifier or target is not visible to the account. |
| API connection failed | Panel DNS, network path, TLS certificate or firewall. Do not disable certificate validation. |
| STOP ABORTED | Inspect the preceding per-target error. No new stop signals were sent if preflight or save phase failed. |
| Restart aborted / shutdown incomplete | A save or stop failed or timed out. Inspect game state and logs. Only start after resolving the error. |
| Controller running but map unavailable | Controller state is not game readiness. Use status and the individual game console. |
| Unrecognized command | Use the configured alias (not the game session name) and help. |
| Controller starts too slowly | Increase CPU allocation moderately; Python startup can be throttled with a very small CPU cap. |

## Updating an existing controller

Follow [Updating](INSTALLATION.md#updating). Settings, keys and data are kept.

Restarting a live controller stops the maps, unless you run `update prepare` first.

See [What was tested](TESTING.md) before you rely on a function.

## Upstream references

- [Client API power endpoint](https://docs.pterodactyl.io/v1/api/client-server/post-change-power-state)
- [Pterodactyl Client API permissions](https://docs.pterodactyl.io/v1/api/client-general/get-show-permissions)
