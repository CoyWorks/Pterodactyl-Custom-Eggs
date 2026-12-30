# Troubleshooting

Run `check` first: it names most configuration problems.

| Symptom | Check |
| --- | --- |
| CONFIGURATION ERROR at start | `config/controller.json` is invalid. The message names the line; often a comma is missing or left over. |
| FILE LOCATION ERROR at start | Two versions of the same file exist; see [Layout change in 0.6.0](UPGRADING.md#layout-change-in-060). |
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

Follow [Updating](INSTALLATION.md#updating). Back up `config/controller.json` first, without copying the API key into an unprotected archive. New Egg installation scripts preserve an existing config and key and back up the Python source before replacing it.

The original deployment used hard-coded panel URL and simple string aliases. The generalized config requires panel_url and a server object for each alias with id/save_command. Migrate manually using controller.example.json; do not copy the example IDs into production. Run `python3 -m py_compile controller.py` before loading. Restarting a live controller stops the maps, unless you run `update prepare` first.

## Testing

The repository includes mock-based unit tests for ordering, failures, permissions-independent state behavior and config validation. These do not contact a real Pterodactyl instance or prove the underlying game has completed a disk write. Test a real install and shutdown using a non-production cluster before public release.

## Upstream references

- [Client API power endpoint](https://docs.pterodactyl.io/v1/api/client-server/post-change-power-state)
- [Pterodactyl Client API permissions](https://docs.pterodactyl.io/v1/api/client-general/get-show-permissions)
