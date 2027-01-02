# Game updates

ARK servers on Pterodactyl normally update themselves while they start. The controller shows which maps are behind, and can restart only those.

Open **Mods** in the dashboard, or type `game`. Per map you see whether it has the newest version of the ARK server and when it was last updated.

| What you see | What to do |
| --- | --- |
| Old version; restart to update | Restart the map |
| Old version; updates at the next start | Nothing; the map is offline |
| This map does not update at a start | Set `AUTO_UPDATE` to `1` under **Startup** of the map |
| Still the old version after the last start | The download failed. Look at the console of the map, and at its free disk space |
| The maps do not have the same version | Restart the old ones. Players may not be able to travel between different versions |

## Update at night

Add a [schedule](SCHEDULES.md) with the action **Restart to update**. At that time the controller restarts only running maps for which the last check found a newer game or mod. It warns players, checks that nobody is online and saves first, like every scheduled restart. When there is nothing new, nothing happens.

Each set of updates leads to one successful restart. A restart that was refused or failed is tried again the next time. A map that stays on the old version is not restarted every night.

The check runs every 3 hours when such a schedule is on, or when you turn on a notice on the Mods page. The notices are `game_update_available` and `mod_updated`, in the activity and on [Discord](DISCORD.md).

## Where it comes from

- The installed version: `steamapps/appmanifest_376030.acf` on the map. This needs **File > Read content** for the API account. The file is read after every start of the map; each read is visible in the activity log of the panel.
- Whether a map updates itself: the variable `AUTO_UPDATE`, which needs **Startup > Read**.
- The newest version: `api.steamcmd.net`, a public service by volunteers. Steam offers no web address of its own for this. Only the number of the ARK server is sent. When the service does not answer, the version is unknown and nothing is restarted for it.
- Health monitoring must be on to know since when a map runs.

The controller never uses **Reinstall Server**, because that can remove files. A map on a beta branch is shown as unknown.

**There is no way back** to an older game version through the controller. Worlds normally keep working after an update, but make a [backup](PANEL_BACKUPS.md) before a big one.
