# Sleep when empty

A map on which nobody plays can stop by itself, so it uses no memory or CPU. Open **Schedules** in the dashboard and choose per map after how long, or type `map edit ragnarok sleep_after_minutes=60`. Use `-` as the value to turn it off. It is off by default. Players can start it again themselves with the [Discord bot](DISCORD_BOT.md).

After that time without players, the controller saves the map and stops it in the normal way, with the same player check, save check and backup policy as your own stop.

- **Waking:** press **Start**. A [user](USERS.md) who may operate the map can do that too. Starting ARK takes a few minutes, so it does not wake by itself when somebody tries to join.
- After a start, the full time counts again.
- A sleeping map shows "Asleep" in the dashboard and on the [join page](JOIN_PAGE.md). It stays asleep when the controller restarts.

A map stays on when:

- the number of players is unknown, for example because RCON does not answer;
- a schedule is waiting for this map, or another action is running;
- the [mode](SCHEDULES.md#mode) is Keep on or Paused.

When saving or stopping fails, the controller tries again after half an hour.

**Good to know:** somebody who is still loading into the map may not be counted yet, and can be disconnected when that happens exactly at the end of the time. Choose at least 30 minutes to make that unlikely. ARK does not go on while a map is off: crops and dinos in the world wait. ARK catches up on some of it, such as food, after the start.

It needs `players.enabled`, `health.enabled` and RCON for the map. `sleep` in the console shows the setting of every map. The notice is `map_asleep`.
