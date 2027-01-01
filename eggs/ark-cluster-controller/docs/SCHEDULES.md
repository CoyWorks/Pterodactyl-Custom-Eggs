# Schedules

Open **Schedules** in the dashboard to start, stop, restart, save or back up maps at fixed times.

- **Opening hours** makes two schedules: one that starts the map and one that stops it. A closing time before the opening time falls on the next day.
- **New schedule** is one action at one time on the days you choose. **Restart to update** restarts only maps that have an update waiting; see [Game updates](GAME_UPDATES.md).

The times follow the time zone of your browser, also in summer and winter time. The first schedule turns **Run schedules** on.

## What happens at the time

A scheduled stop or restart needs the player check (`players.enabled`). Players are warned in the game and every map is saved first. When a save fails, nothing is stopped.

### When players are still online

The action waits until nobody is online, by default up to 30 minutes (`players.max_defer_seconds`). After that, each schedule does what you chose:

- **Go on:** the normal countdown starts, by default 5 minutes, then the maps are saved and restarted or stopped. Players already get a message when the waiting starts, unless it can take more than an hour. This is the default for a restart.
- **Skip it this time.** This is the default for a stop, such as the closing time of opening hours.

So with the default times, a restart planned at 05:00 happens at about 05:35 at the latest. When everybody leaves earlier, the countdown starts then. When the controller cannot see whether somebody is online, it acts as if somebody is.

With several maps in one schedule, somebody on one map keeps all of them waiting.

An action that waits is shown at the top, with **Skip this time**. Each schedule shows what happened the last time and why it was skipped.

A moment that was missed, for example because the controller was off, is not repeated.

## Mode

A mode holds back scheduled actions for a while. It never starts or stops a map by itself.

| Mode | Scheduled actions | Crashed maps start again |
| --- | --- | --- |
| Normal | All | As set per map |
| Keep on | No stops. Useful when everybody wants to play on | As set per map |
| Away | No starts and restarts. Maps that close, stay closed | No |
| Paused | None. Useful while you work on a server | No |

Choose how long it lasts, or change it back yourself. Actions of your own always work.

## Console and file

`schedule list` shows the schedules, `schedule mode away 7d` sets a mode. The rest is described in [Maintenance](MAINTENANCE.md#configure-schedules). Schedules are stored under `scheduler` in `config/controller.json`.

Do not plan the same map in the schedules of Pterodactyl as well; the two do not know about each other.
