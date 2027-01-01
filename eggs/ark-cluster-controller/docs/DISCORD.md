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

New events in 0.6.0: `operation_interrupted` when the controller was cut off during an action, and `web_denied` after repeated refused access to the dashboard. `map_discovered`, `map_missing` and `map_found`; `cluster_problem` and `cluster_recovered`. An existing filter must include them, for example with `web_denied`, `map_*` and `cluster_*`; `operation_*` covers the first.

Since 0.7.0, changes to game settings send `setting_queued`, `setting_applied`, `setting_failed` and `setting_uncertain`. Use `setting_*` to receive them all. `setting_uncertain` means that a map was not started.

Also since 0.7.0: `map_crashed`, `map_crash_restarted`, `map_stopped_outside` and `map_restart_stopped`. `map_*` covers them. The last one means that a map stays down until you act.

The [player list](PLAYERS.md) sends `player_list_written`, `player_list_failed` and `player_list_conflict`, without names or IDs. Use `player_list_*` for all of them.

Since 0.8.0: `backup_check_failed`, `restore_started`, `restore_completed` and `restore_failed`. Use `backup_*` and `restore_*`.

Also since 0.8.0: `map_started_outside`, `mod_updated`, and `join_hint_sent` without the name of the player.

Since 0.9.0: `game_update_available`, `game_updated`, `mode_changed`, `mods_changed` and `mods_change_failed`.

Since 0.10.0: `map_asleep`, `backup_copied` and `backup_copy_failed`.
