# Player-aware scheduled maintenance (ARK SE)

All new features are disabled unless explicitly enabled in `config/controller.json`. Enable direct RCON first, with private endpoints and per-map key files. Use `players all` to validate `ListPlayers` with both empty and populated servers, including Steam and Epic clients.

## Player policy

`players.enabled` enables a live presence check before a manual stop/restart and again immediately before issuing stop signals. A verified empty result or offline state is required. Any player presence, malformed reply, timeout or unknown state blocks the operation. Counts are lower bounds; no player identities are logged. `stop all force` and `restart all force` bypass only the player check, not save or mandatory backup checks. With player awareness disabled, manual actions do not look at players.

- `policy`: `defer` (retry until deadline) or `skip` (skip occupied/unknown scheduled maintenance).
- `max_defer_seconds`: maximum deferral (default 1800).
- `force_after_deadline`: false by default. Applies to scheduled stops without `when_online`: with true, occupied or unknown maps are stopped after the deadline and countdown.
- `when_online` on a schedule: `continue` or `skip` when players are still there, or their number is unknown, after the deadline. Without it, a restart or update continues. See [Schedules](SCHEDULES.md#when-players-are-still-online).
- `timeout_seconds`, `probe_interval_seconds`: RCON timeout and presence refresh interval.
- `warnings_seconds`: remaining seconds for best-effort RCON Broadcast announcements (default 300, 60, 10); empty list disables countdown.
- `manual_force_delay_seconds`: default duration for an explicitly requested manual forced countdown (default 300, range 1–3600).

## Announced forced manual maintenance

Use `restart all force in 5m`, `stop island force in 60s`, or `restart all force countdown` (configured default). This is separate from both ordinary player-aware maintenance and the existing immediate `force` override. It does not require the calendar scheduler or player-awareness policy to be enabled, but requires live mode, and every map in the selected alias/group/all must be enabled and confirmed running. Delays support whole seconds or minutes, between 1 second and 1 hour.

The controller broadcasts immediately, then at configured `warnings_seconds` milestones shorter than the requested delay; an empty milestone list still sends the initial warning. The timer is monotonic and starts after the initial RCON exchange; later warnings never shorten the advertised remaining time. Broadcast exchange success is not proof that the client displayed the message. Failed exchanges, missed milestones, changed config/targets or a target not running before execution abort the delayed operation. The final countdown is followed by the normal save/verification/required-backup/graceful-shutdown workflow with **only** player presence overridden. Shutdown begins no earlier than the countdown ending; actual restart time includes the normal save/backup and startup durations.

Use `maintenance status` to see the remaining time or `maintenance cancel` before the shutdown phase. A cancellation is logged and emitted to Discord, and the warned players see a message that the maintenance is cancelled. The dashboard can start and cancel the same countdown; see [Web UI](WEB_UI.md). To guarantee warning capacity, this version permits only one pending manual countdown and reserves all controller mutations (including disjoint maps and config reload/edit) during it. A calendar job already pending prevents a new manual countdown; calendar occurrences due during a countdown are claimed and skipped. Read-only status remains available, although a bounded RCON exchange may briefly occupy the shared lock. After the countdown enters shutdown, cancellation is no longer possible. The timer is memory-only and never replayed on controller restart; ordinary controller shutdown/autostart behavior is unchanged. Direct Panel or other external power actions are outside this reservation.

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

## Remembered state and interruptions

The controller remembers in `data/controller.sqlite3` which maps should be online and which operations ran. The panel remains the authority on the real state.

| Situation at a controller start | What happens |
| --- | --- |
| The controller was stopped normally and stopped the maps | Autostart starts them again |
| A map was stopped by an operator or schedule | It stays offline; the console names it |
| That map is running after all, because someone used the panel | It is adopted as online |
| No information, such as after the first update | Autostart starts it, as before |
| Autostart is off, blocked, or skipped after an update | Nothing starts; health reports a map that should be online |
| An operation was cut off | It is reported as `INTERRUPTED` with the signals sent and the current state. Review it and give a new command if needed |

An interrupted operation is never repeated, because a stop or restart could already have been carried out. `history` shows the last 20 operations. They are kept for 90 days. The scheduler keeps its own record of each due moment, which prevents a schedule from running twice.

If the file cannot be used, autostart and schedules are refused and the console explains why. Saving, stopping and starting by hand continue to work. A disk that is full is the most likely cause. If the file is damaged: run `update prepare`, stop the controller, delete `data/controller.sqlite3` and start again. Maps then start as after a first installation. A map with an unfinished restore stays blocked, also then; see [Backups](PANEL_BACKUPS.md#restore-a-world).

Only one controller process can use the same files.

## History

The same file keeps events for 90 days, up to 20,000: operations with their source, health changes and alerts, saves, backups, schedules, configuration changes, controller starts and refused access to the dashboard. Use the History page of the [dashboard](WEB_UI.md), or `history events` and `history problems` in the console.

- Player names, message texts, addresses, passwords and configuration values are never stored.
- The source says where an action came from, such as `web` or `scheduler`. For the dashboard it also names the [user](USERS.md).
- Actions done directly in the panel are not recorded as operations. With health monitoring on, you do see the state of the map change.
- The history only reports. It never starts or repairs anything.
