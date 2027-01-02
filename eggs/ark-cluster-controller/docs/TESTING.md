# What was tested

Automated tests run at every change, on simulated panels and maps. They cannot prove that the game really stored a world. This page lists what was also seen on a real cluster of three maps.

## Seen on a real cluster

Between 29 December 2026 and 2 January 2027, with versions 0.5.0 to 0.10.0-rc.4 of the controller. The versions of the panel, Wings and the game were not recorded.

| Function | Result |
| --- | --- |
| Update with a running map | The map kept running |
| Save, checked by world file | `SAVE VERIFIED` through the panel, before a stop from Discord |
| Objects after a stop | Still there after a stop through the controller and after Stop in the panel |
| A map that was stopped on purpose | Stayed offline when the controller started again |
| Controller killed during a save | Reported as interrupted; nothing was repeated |
| Player check | Stop refused while somebody was online; went on with force |
| Countdown | Players warned, then saved and stopped |
| Restart of several maps | All maps back |
| Panel backup and restore | Backup read back, safety backup made, world restored with the same size |
| Game settings | Written to three maps |
| Sleep when empty | Map stopped by itself and started again from Discord |
| Discord bot | Status, start and stop, with the name in the history |
| Notifications | Received in Discord |

## Not seen on a real cluster yet

| Function | What is missing |
| --- | --- |
| Copies outside the node | A real panel and provider; tested with a real S3 server and a simulated panel |
| Player list | Writing it to a real map |
| A map that stays blocked after an unfinished restore | Tested with a simulated panel |
| Settings profiles | Applying one to a real map |
| Mod list | Changing and removing a mod on a real map |
| Rain and fog | Whether the commands work, per map |
| Player check | Steam and Epic players, each on their own |
| Coordinated restore of all maps with the transfer folder | A full drill with the [host tools](../backup/host_tools/README.md) |

## Needed before 1.0

| Test | Good when |
| --- | --- |
| Normal restore with the panel | World, survivors and tribes are back |
| Controller stopped during a restore | The map does not start afterwards, until a restore succeeds or you accept the world |
| Restore of a copy to a new server | Only that server changed |
| Remove a mod | The backup before it can be restored |
| Player list and a settings profile | In place before the map starts |
| Steam and Epic players | Both are counted |
| Restore of all maps with the transfer folder | Worlds and transferred items belong together |

Simulated at every change: a damaged or removed history, a changed configuration during a copy or restore, clocks that differ, and going back to an older version.

## Test it on your own cluster

Use a map that may break, or the steps that change nothing, before you rely on the controller:

1. `check` shows no `FAIL`.
2. `save MAP` ends with a confirmed save. Use [save verification](SAVE_VERIFICATION.md) if you can.
3. Place something in the game, `stop MAP`, `start MAP`, and look whether it is still there.
4. Try `stop MAP` while you are online. It must be refused.
5. Make a [backup](PANEL_BACKUPS.md), wait until it was read back, and restore that same backup.
6. Type `update prepare`, restart the controller and see that the maps keep running.
