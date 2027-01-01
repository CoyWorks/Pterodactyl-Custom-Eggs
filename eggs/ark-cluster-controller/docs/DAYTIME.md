# Day, rain and fog

**Make it day** sets the time to 08:00 for everyone on a running map and asks the game to stop rain and fog. Find it on every map in the dashboard, and at the top for all running maps at once. Or use:

- `/ark day MAP` in Discord, for roles in the **Make it day** table of the [Discord bot](DISCORD_BOT.md)
- `day island` or `day all` in the console

It also works while people play, and it needs no restart. Nothing else in the world changes.

## Rain and fog

Setting the time is a normal command of ARK. Stopping the weather is not: the commands have another name on almost every map, and some maps have none. The controller therefore sends every known form, and the map ignores what it does not know. The console shows what the map answered. ARK usually gives no useful answer, so look in the game to see whether it worked. New rain or fog can also start again later.

## Always more day

These game settings work better than pressing a button every evening. Change them under **Settings** in the dashboard; they are used after the next start of the map.

| Setting | Meaning |
| --- | --- |
| `DisableWeatherFog` | `True` turns fog off for good |
| `NightTimeSpeedScale` | Higher is a shorter night. `3` makes the night pass three times as fast. |
| `DayTimeSpeedScale` | Lower is a longer day. `0.5` makes the day last twice as long. |
