# Player-aware scheduled maintenance (ARK SE)

All new features are disabled unless explicitly enabled in `controller.json`. Enable direct RCON first, with private endpoints and per-map key files. Use `players all` to validate `ListPlayers` with both empty and populated servers, including Steam and Epic clients.

## Player policy

`players.enabled` enables a live presence check before a manual stop/restart and again immediately before issuing stop signals. A verified empty result or offline state is required. Any player presence, malformed reply, timeout or unknown state blocks the operation. Counts are lower bounds; no player identities are logged. `stop all force` and `restart all force` bypass only the player check, not save or mandatory backup checks. With player awareness disabled, manual actions retain their legacy behavior.

- `policy`: `defer` (retry until deadline) or `skip` (skip occupied/unknown scheduled maintenance).
- `max_defer_seconds`: maximum deferral (default 1800).
- `force_after_deadline`: false by default; explicitly enabling it permits occupied/unknown maps to be stopped after the deadline and countdown.
- `timeout_seconds`, `probe_interval_seconds`: RCON timeout and presence refresh interval.
- `warnings_seconds`: remaining seconds for best-effort RCON Broadcast announcements (default 300, 60, 10); empty list disables countdown.

## Configure schedules

Example: edit the existing `scheduler` section:

```json
{
  "enabled": true,
  "schedules": [
    {
      "name": "weekly-restart",
      "action": "restart",
      "target": "all",
      "time": "05:00",
      "timezone": "Europe/Amsterdam",
      "days": [1],
      "enabled": true
    }
  ]
}
```

Actions: start, stop, restart, save, backup; target: alias, named group or all. ISO days: Monday=1, Sunday=7. Time uses an installed IANA timezone; ensure the controller image has timezone data (UTC is also supported). Each schedule name is unique. The controller must be running at the scheduled minute. Missed times are never replayed, nonexistent DST times are skipped, repeated times run at most once. A persistent `scheduler-state.json` journal claims an occurrence before work begins; an interrupted occurrence does not automatically retry on controller restart. Back it up alongside configuration.

Scheduled stop/restart requires player awareness. Restart targets only maps already running at the start; offline maps are not automatically brought up. Countdown resets if players arrive, except under explicitly configured forced-deadline behavior. Save confirmations and required backups still apply. If a pre-stop backup is attempted, a second SaveWorld is required after it, and player presence is checked again. A failure prevents every new stop signal. Without file verification this is RCON-confirmed only. The final save-to-stop window still includes parallel-worker completion, player checks and API calls; the actual ASE egg stop behavior must be tested on a disposable map (check the world file mtime and persisted changes after a normal stop). A failed offline poll is retried up to the configured stop timeout; if restart aborts after shutdown begins, check the explicitly reported maps and recover manually. No automatic start after an unconfirmed stop. No scheduler operation should be run alongside independent external power automation. External panel actions, client joins and transfers may still race with checks; use a maintenance window for important operations.

## Console

- `players all` / `players island`
- `schedule list` / `schedule preview` (next execution times)
- `schedule history` (last 20 journal entries)
- `schedule enable weekly-restart` / `schedule disable weekly-restart`
- `config reload` after editing schedules or policies.

Verify the scheduler and countdown in a staging environment before enabling it in production. Never use force as a routine workaround for unverified RCON.

### Pending jobs and preview

`schedule preview` resolves enabled map aliases and prints the time zone, next run, presence policy, countdown and backup policy without RCON or power requests. Cached presence expires after `max_sample_age_seconds` (default 15); a backwards wall-clock change also causes a new sample. A pending power operation is cancelled if a controller power intent changes on one of its own target maps, its map selection/specification changes or its player/backup policy changes. A disjoint map's power intent does not cancel it. Each sampled minute's due occurrences are journaled before any operation, then processed serially with fresh time. Older pending power operations reserve their targets; within a batch, configuration order determines precedence. A later overlapping start/stop/restart is skipped as a whole (no partial power action), with a recorded reason, even if the earlier job is deferred. Save/backup jobs do not reserve power targets; they run serially and may fail if their target state has changed. A minute never sampled because a previous operation or external lock occupied the controller is still not replayed. External panel actions remain outside the controller's lock.
