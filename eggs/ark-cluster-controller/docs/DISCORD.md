# Discord integration

Outbound webhook notifications only. No Discord bot, inbound game commands or player identities. Create a webhook in a private operations channel and put its complete HTTPS URL in a protected controller file `discord.ops.key` (mode 0600, one line). Never put URLs in configuration, GitHub or console logs.

Example `discord` section:

```json
{
  "enabled": true,
  "destinations": {
    "ops": ["health_alert", "health_recovered", "schedule_*", "backup_*", "operation_*", "maintenance_*"]
  },
  "dedup_seconds": 120,
  "timeout_seconds": 5,
  "max_retries": 2
}
```

Add other named destinations and corresponding `discord.NAME.key` files if desired. Event filters accept exact names, prefix wildcards or `*`. Enable health monitoring separately to receive health events. Run `config reload`, then `discord test`; inspect actual delivery to the intended channel. Requests are limited to official HTTPS Discord webhook URLs, without redirects or mentions. Delivery is asynchronous and best-effort with bounded retries/queue and deduplication. Delivery failure never changes game power or save decisions. Pending messages are not durable and can be lost when the controller exits. No notifications are sent by default.

### Filtering, rate limits and rotation

The existing destination event array remains supported. A destination can alternatively be configured with `{"events": ["health_*", "backup_*"], "min_severity": "warning"}`. Severity is info, warning or error; health alerts and failures are errors, deferrals/skips/blocked operations/countdowns are warnings. `min_interval_seconds` sets a per-destination minimum send interval (default 1, range 0–60). HTTP 429 Retry-After is respected: if beyond the bounded delivery window, messages are dropped rather than retrying early. Inspect the controller console for generic delivery failures. To rotate a webhook, replace its protected key file atomically, revoke the old webhook in Discord and run `discord test`; no controller restart is necessary. A disabled destination stops queued delivery when the worker next checks configuration.
