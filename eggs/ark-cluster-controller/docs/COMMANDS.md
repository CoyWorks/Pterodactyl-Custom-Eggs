# Commands

Use the Pterodactyl console of the **controller**, not a managed game server. Replace an alias with one from controller.json.

| Command | Behavior |
| --- | --- |
| status | Read current Pterodactyl states for all maps, including disabled ones. |
| status island | Read one map's state. |
| save all | Require World Saved over fresh RCON for selected running maps. |
| save ragnarok | Require World Saved over fresh RCON for one map. |
| start all | Start offline maps; skip already running/starting ones. |
| start island | Start only one map. |
| stop all | Preflight, save every selected running map, wait, then gracefully stop and confirm offline. |
| stop ragnarok | Save and stop only one map. |
| restart all | Run the complete stop workflow, then start all selected maps only if it succeeded. |
| restart island | Save, stop and start one map. |
| health [all/alias/group] | Show cached container health and optional ARK query readiness; see [Health Monitoring](HEALTH.md). |
| recovery | Show per map whether it starts again after a crash, recent automatic starts and what is known about a map that is down; see [Crashes](HEALTH.md#crashes). |
| players [all/alias/group] | Fresh RCON player presence; unknown is not empty. |
| stop all force / restart all force | Override player check only; saves and mandatory backups remain enforced. |
| restart all force in 5m / stop island force in 60s | Announce a one-off forced operation, wait, then use the existing safe workflow even if players remain online. |
| restart all force countdown | Use the configured manual force delay (default 300 seconds). |
| maintenance status / maintenance cancel | Show or cancel an outstanding manual countdown before its shutdown phase. |
| day all / day island | Make it morning on running maps and try to stop rain and fog; see [Day, rain and fog](DAYTIME.md). |
| broadcast all MESSAGE / broadcast island MESSAGE | Show a message in the game on selected running maps, through RCON. At most 200 characters on one line; accents become plain letters, and emoji and the pipe character are refused. |
| settings / settings MAP | Show the differences in game settings between the maps, or what one map changes from the defaults; see [Game settings](GAME_SETTINGS.md). |
| settings set MAP\|all NAME VALUE\|default | Change a game setting now, or at the next start when the map is running. |
| settings changes / settings cancel ID / settings accept MAP | List changes, cancel a waiting one, or accept the current file after a failed write. |
| backup enable\|disable / backup retain LAST DAILY WEEKLY\|off / backup restore MAP ID | Backups with the panel; see [Backups](PANEL_BACKUPS.md#console). |
| backup offsite \[now\|verify MAP\|restore MAP ID\] | [Copies outside the node](OFFSITE_BACKUPS.md#console). |
| schedule mode NAME [DAYSd] | Hold back scheduled actions: normal, keep-on, away or paused; see [Schedules](SCHEDULES.md). |
| sleep | Show which maps stop when nobody plays; see [Sleep when empty](SLEEP.md). |
| mods | Show the mods of every map and which were updated on Steam; see [Mods](MODS.md). |
| game | Show the version of the ARK server per map; see [Game updates](GAME_UPDATES.md). |
| whitelist / whitelist add ID NAME / whitelist remove ID | Show or change the list of allowed players; see [Players](PLAYERS.md). |
| whitelist sync MAP on\|off / whitelist resolve MAP add\|overwrite | Keep the list of a map equal to the main list, or choose after somebody changed the file. |
| profiles / profiles show NAME | List settings profiles and how much each map differs, or show one; see [Game settings](GAME_SETTINGS.md#profiles). |
| profiles save MAP NAME / profiles apply MAP\|all NAME / profiles delete NAME | Make a profile from a map, apply it, or delete it. |
| history | Show the last 20 operations with time, source and result. |
| history events [MAP] / history problems [MAP] | Show the last 20 events, or only warnings and errors, for all maps or one map. |
| setup | Create the key files this configuration needs, as empty private files to fill in under Files. Creates `secrets/webui.key` with a random password if the dashboard is enabled. |
| check | Test panel access, permissions, RCON, game query, key files and the dashboard configuration. Changes no settings and sends no saves or power actions. |
| version | Show the running controller version and mode. |
| update check | Look for a newer controller release on GitHub now. Reports only; never installs. |
| update prepare / update cancel | For 10 minutes, let the next controller stop, restart or reinstall leave all maps running; see [Updating](INSTALLATION.md#updating). Blocks other actions meanwhile. |
| update prepare rollback | The same, but for going [back to 0.5.0](UPGRADING.md#going-back-to-050): at the stop, configuration, keys and data move back to the server root. |
| schedule list / schedule preview | Show configured schedules and next times. |
| schedule history | Show recent execution claims and results. |
| schedule enable NAME / schedule disable NAME | Edit an existing schedule's enabled flag. |
| backup status | Report recent bridge and configured watcher restore points (cached when unchanged). |
| backup verify | Recheck every configured archive; may be slow. |
| backup all/alias/group | Save running maps, then request a host snapshot. |
| discord test | Queue a test notification for configured destinations. |
| discord bot | State and rights of the [Discord bot](DISCORD_BOT.md). |
| help | Show commands and configured aliases. |

Power and save actions accept a map alias, named group, or `all` and exclude disabled maps. An explicit action against a disabled map is rejected. Status includes disabled maps. No roster or group command stops or starts a game.

## Cluster management

| Command | Behavior |
| --- | --- |
| discover / discover import ID NAME | Compare the panel with the configured maps, or add a new server, disabled; see [Discovery](DISCOVERY.md). |
| map list | Show aliases, IDs, enabled status and Pterodactyl state. |
| map add aberration fedcba98 | Verify API access and add a map. Example ID only. |
| map edit aberration id=abcdef01 | Change a map's ID after validating access. |
| map edit aberration query_host=ark.example.invalid query_port=27017 | Configure optional health query endpoint metadata. |
| map edit aberration save_command="SaveWorld" | Set the save command. Quote values containing spaces. |
| map disable aberration | Exclude from game actions without stopping it. |
| map enable aberration | Verify API access and include it in game actions again. |
| map remove aberration | Remove only the local entry; first remove group references. |
| group list | List configured groups. |
| group set adventure island ragnarok | Create or replace a named group. |
| group remove adventure | Remove the group without touching maps. |
| stop adventure | Use the normal safe stop workflow for enabled maps in the group. |
| config reload | Validate and activate manually edited configuration without power operations. |

Map options are `id`, `save_command`, `query_host`, `query_port`, `rcon_host`, and `rcon_port`. To clear an endpoint, set both its fields to `-`. Credentials must not be provided as map options. Read-only mode still allows roster configuration; it continues to block every game mutation.

## Pterodactyl power buttons

- **Start:** starts the controller; with autostart enabled and no guard marker, starts offline managed servers, except maps that were stopped on purpose earlier.
- **Stop:** sends the Egg's `shutdown` command, which runs the same pre-save/stop workflow and exits the controller. After `update prepare`, it exits without stopping any map.
- **Restart:** panel stops then starts the controller. With an enabled autostart setting this acts as a cluster restart; if shutdown was incomplete, the guard blocks automatic start. With autostart disabled, use `restart all` for cluster restart.
- **Kill:** avoid it. Forced termination of the controller does not coordinate shutdown of games.

The pre-stop SaveWorld commands use fresh private-network RCON connections in parallel. Only the matching World Saved response counts as confirmation; disk durability is not independently verified. Any missing or failed confirmation aborts before new stop signals. The controller then waits the configured delay and issues graceful stop signals. If a target is already starting, it refuses the shutdown rather than assume a save was possible. If Pterodactyl forces the controller down before its workflow finishes, inspect the target states and guard before resuming.

See [Maintenance](MAINTENANCE.md), [Backup](BACKUP.md) and [Discord](DISCORD.md) for opt-in settings and safety limitations.

`save-status [all|alias|group]` shows the last observed file verification result and last verified time (in-memory, per current map configuration). See [Save verification](SAVE_VERIFICATION.md). Where enabled, save/backup/stop/restart require both RCON confirmation and a fresh stable world file.
