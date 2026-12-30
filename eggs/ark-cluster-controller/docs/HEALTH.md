# ARK SE health monitoring

Monitoring is opt-in and read-only. It does not start, stop, restart, or save any map, even when the controller is in live mode.

## Configure

In `config/controller.json`, set health.enabled to true, then use config reload. For each map, configure its actual UDP game query host/port, not the game connection port or RCON port. Example:

```json
{
  "health": {
    "enabled": true,
    "poll_interval_seconds": 30,
    "api_timeout_seconds": 10,
    "query_timeout_seconds": 3,
    "startup_grace_seconds": 300,
    "failure_threshold": 3,
    "recovery_threshold": 2,
    "max_backoff_seconds": 120,
    "stale_after_seconds": 180
  },
  "servers": {
    "island": {
      "id": "01234567",
      "query_host": "ark.example.invalid",
      "query_port": 27015
    }
  }
}
```

Merge these settings into your existing `config/controller.json`; never replace the rest of the instance configuration with this partial example. The example host and ID are placeholders.

- Poll interval 5–600 seconds. Failed observations back off exponentially to max_backoff_seconds; recovery is confirmed by consecutive successful samples.
- API timeout 1–30 seconds and query timeout 1–15 seconds. UDP challenge exchange shares the query deadline; OS DNS resolution may take longer. Numeric addresses bypass DNS resolution; the probe uses the first resolved UDP address.
- Startup grace 15–1800 seconds, failure and recovery thresholds 1–20 samples.
- max_backoff_seconds must be at least poll_interval_seconds; stale_after_seconds must exceed max_backoff_seconds.
- Network: the controller must be able to send UDP to the map query endpoint, with replies allowed. Docker networks, port mappings and firewalls may affect this. Do not expose RCON or broaden API permissions for this feature.
- No query endpoint: container status is available, but running-unverified is **not** game readiness.

## Console

Use health, health all, health island, or health GROUP. Cached status includes container state, recorded power intent, game query result, CPU (Pterodactyl absolute percentage), RAM/disk bytes converted to MiB, API uptime if reported (ms converted to seconds), a lower-bound observed active duration, sample time and last successful API poll. Missing metrics are n/a; stale records show no current metrics.

| Health status | Meaning |
| --- | --- |
| ready | Running container and a valid A2S_INFO query response. Does not prove a player can join. |
| running-unverified | Running container with no configured game query. |
| starting | Start requested, container starting, or game query still within startup grace. |
| stopping | Container stopping or reasonably recent stop request. |
| offline | Controller intentionally requested offline. |
| offline-unclassified | Offline without a recorded controller power request. |
| disabled | Map excluded from controller actions. |
| unexpected-offline | Map is offline after controller requested online and grace expired. |
| degraded | Startup/shutdown stalled beyond grace or container contradicts recorded intent. |
| unreachable | Container running, but configured query did not respond validly. |
| unknown | Resource request failed, or no current observation. |
| stale | Cached observation older than configured stale limit. |

Intent is in-process and only reflects explicit controller operations. It is not persisted across controller restarts, and power changes made directly in Pterodactyl are not attributed to the controller. An unexpected-offline status can therefore also reflect externally initiated maintenance. Polling is sequential and defers during controller operations, so sample freshness depends on map count and network timeouts. Configuration or power changes during a probe discard that observation.

Health events are emitted as structured HEALTH_EVENT JSON lines; transition events are informational, health_alert and health_recovered use the configured consecutive-sample thresholds. Planned offline/disabled transitions suppress a prior alarm. Discord integration is not yet implemented.

## Compatibility and limitations

This initial probe supports single-datagram Source-format A2S_INFO responses and one server challenge exchange. Split/compressed or otherwise unsupported results are treated as a failed probe, never ready. Correct endpoints must be verified with the actual ASE map build and Steam/Epic crossplay installation. Query results are not authoritative player-awareness data; no player counts are surfaced to maintenance logic in this release. Game readiness is reachability, not verified joinability.

References:
- https://docs.pterodactyl.io/v1/api/client-server/get-resource-usage
- https://developer.valvesoftware.com/wiki/Server_queries

With `players.enabled` and RCON configured, health monitoring also counts players about once a minute per running map, for the dashboard. Names are not kept. A failed count is shown as unknown and has no influence on the health state.
