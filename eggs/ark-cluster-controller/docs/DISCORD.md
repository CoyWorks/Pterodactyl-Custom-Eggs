# Discord notifications

Messages from the controller to a channel, through a webhook. To start, stop or save maps from Discord, see [Discord bot](DISCORD_BOT.md). Create a webhook in a private operations channel and put its complete HTTPS URL in a protected controller file `secrets/discord.ops.key` (mode 0600, one line). Never put URLs in configuration, GitHub or console logs.

Example `discord` section:

```json
{
  "enabled": true,
  "destinations": {
    "ops": ["health_alert", "health_recovered", "schedule_*", "backup_*", "operation_*", "maintenance_*", "restart_failed", "shutdown_failed", "update_available"]
  },
  "dedup_seconds": 120,
  "timeout_seconds": 5,
  "max_retries": 2
}
```

Add other named destinations and corresponding `secrets/discord.NAME.key` files if desired. Event filters accept exact names, prefix wildcards or `*`. Enable health monitoring separately to receive health events. Run `config reload`, then `discord test`; inspect actual delivery to the intended channel. Requests are limited to official HTTPS Discord webhook URLs, without redirects or mentions. Delivery is asynchronous and best-effort with bounded retries/queue and deduplication. Delivery failure never changes game power or save decisions. On normal shutdown the notifier stops accepting new events, attempts queued notifications for up to five seconds, and logs remaining unconfirmed deliveries. A blocked socket or extended rate limit cannot hold the controller shutdown beyond this drain budget; an in-flight request may still complete or fail after the deadline. Pending messages are not durable and may be lost on shutdown or a forced container kill. `shutdown_failed` is an error event emitted before draining when game shutdown is incomplete; add it to existing destination filters (or use `*`). Requests include a versioned User-Agent; real `discord test` delivery must still be verified. No notifications are sent by default.

### Filtering, rate limits and rotation

Manual delayed maintenance emits `maintenance_countdown`, `maintenance_warning`, `maintenance_cancelled`, `maintenance_failed` and `maintenance_completed` through the same event pipeline. Include `maintenance_*` to receive them. Discord delivery is best-effort; the required in-game RCON warning exchanges, not the webhook, gate the delayed shutdown.

The existing destination event array remains supported. A destination can alternatively be configured with `{"events": ["health_*", "backup_*"], "min_severity": "warning"}`. Severity is info, warning or error; health alerts and failures are errors, deferrals/skips/blocked operations/countdowns are warnings. `min_interval_seconds` sets a per-destination minimum send interval (default 1, range 0–60). HTTP 429 Retry-After is respected: if beyond the bounded delivery window, messages are dropped rather than retrying early. Inspect the controller console for generic delivery failures. To rotate a webhook, replace its protected key file atomically, revoke the old webhook in Discord and run `discord test`; no controller restart is necessary. A disabled destination stops queued delivery when the worker next checks configuration.

### Events

| Filter | Events |
| --- | --- |
| `operation_*` | Start, stop, restart, save and backup: completed, failed or interrupted |
| `health_*` | A map has a problem, or is well again |
| `map_*` | Crashed, started again after a crash, stopped or started outside the controller, asleep, and new, missing or found in the panel. `map_restart_stopped` means that a map stays down until you act. |
| `schedule_*`, `maintenance_*` | Scheduled actions, waiting for players, countdowns |
| `backup_*`, `restore_*` | Backups, copies outside the node, and restores |
| `setting_*` | Game settings. `setting_uncertain` means that a map was not started. |
| `mods_*`, `mod_updated` | The mod list, and mods that were updated on Steam |
| `game_*` | A new version of the ARK server |
| `player_list_*`, `join_hint_sent` | The list of allowed players, and hints, without names or IDs |
| `cluster_*` | A problem between maps was found or solved |
| `update_*` | A new version of the controller |
| `web_denied`, `users_changed` | Refused access to the dashboard after repeated attempts, and changed users |
| `mode_changed` | Another mode for schedules |
