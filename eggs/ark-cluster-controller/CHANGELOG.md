# Changelog

## Unreleased

- Let a map sleep when nobody plays on it, after a time you choose per map. Press Start to wake it. Off by default. See [Sleep when empty](docs/SLEEP.md).
- Keep a copy of every good backup in S3 storage outside the node, read back after the upload, with its own rule for cleaning up, and restore a world from it, also when the node was lost. Off by default. See [Copies outside the node](docs/OFFSITE_BACKUPS.md).
- A Discord bot: see, join, start, stop, restart and save maps from Discord, and see who is playing, with a table per action that says which roles may do it on which maps. Members can also ask for a start, which somebody else agrees to with a button. A map never stops or restarts from Discord while somebody plays. Off by default. See [Discord bot](docs/DISCORD_BOT.md).
- **Make it day** in the dashboard, `/ark day` in Discord and `day` in the console: morning on a running map, and an attempt to stop rain and fog. See [Day, rain and fog](docs/DAYTIME.md).
- The join page has a button to copy an address and one to open the server window of Steam. The Join button is only shown for IP addresses, because Steam does not accept names any more. `/ark join` can open the page. See [Join page](docs/JOIN_PAGE.md).
- A map that is restarted in the panel is no longer called degraded right away. The controller missed the moment that it was offline, and counted the start from the previous one.
- Maps have the same name everywhere, such as The Island, in the dashboard, Discord and the join page.
- Removed: the automatic move of files from versions before 0.6, and `update prepare rollback`. See [Very old versions](docs/UPGRADING.md#very-old-versions) if `controller.json` is still in the server root.
- The guides are rewritten for 1.0, with a list of [what was tested](docs/TESTING.md) on a real cluster. Plans and old test scripts are gone.
- Safer after something went wrong:
  - Waiting game settings and the player list are now also handled before the automatic start of maps when the controller starts. Before, such a map could start with a settings file that was not confirmed.
  - A map does not start after a restore that did not finish, also not after a restart of the controller or with a damaged history, until a restore succeeds or you accept the world with `backup accept MAP` or in the dashboard.
  - A restore replaces nothing without a safety backup that was read back, and compares the files of survivors and tribes afterwards. Files that were not replaced are noticed.
  - A copy from outside the node is checked again while it is sent to the map. A changed configuration can no longer move a restore to another server, or clean up another storage.
  - A backup must contain the configured world, with the save that was just made. Old backups are removed only after a new one was read back.
  - The backup bridge is refused when it uses the name of a map for another server.
  - You are warned when a new mod list reached only some of the maps.
  - A player list that was only half written is put back.
- Operators in the dashboard can no longer make backups through the API; they never had a button for it. A confirmation or preview is only valid for the person who asked for it, and for the same server.
- **Restart to update** tries again the next time when the restart was refused or failed.
- An update also keeps a copy of `config/` and `data/`, so that you can [go back](docs/UPGRADING.md#going-back).

## 0.9.0

- A Schedules page: opening hours per map, other schedules, what happened the last time, and skipping an action that waits for players. See [Schedules](docs/SCHEDULES.md).
- A planned restart now goes on when players are still online after the wait (30 minutes by default): players are told at once, get the normal countdown, and every map is saved first. Before, it was skipped. A planned stop is still skipped, and you can choose this per schedule. See [Schedules](docs/SCHEDULES.md#when-players-are-still-online).
- Modes that hold back scheduled actions for a while: keep on, away and paused.
- See which maps run an old version of the ARK server, with an optional notice. A schedule with **Restart to update** restarts only maps that have a game or mod update waiting. See [Game updates](docs/GAME_UPDATES.md).
- The Mods page looks at the installed mod files, so it also shows mods that are not installed yet.
- One list of mods for all maps: add, remove, order and choose maps per mod, with a preview, a backup before a mod is removed, and undo. See [Mods](docs/MODS.md#change-mods).
- More dashboard users: look, operate or everything, per map. The history shows who did something. See [Dashboard users](docs/USERS.md).

## 0.8.0

- Backups with Pterodactyl itself, without a service on the node: a Backups page to make, check, lock and restore world backups per map, and an optional rule that cleans up old ones. Every backup is read back. A restore first makes a safety backup and never starts the map. One button switches from the bridge. Off by default. See [Backups](docs/PANEL_BACKUPS.md).
- A Mods page: which mods each map uses, where that differs, and which were updated on Steam after a map started. Optional notice of updates. See [Mods](docs/MODS.md).
- See on which maps a player has a survivor. Optionally remember who played where for 90 days, and tell a player in the game when they join a map without a survivor but have one elsewhere. Off by default. See [Players](docs/PLAYERS.md#survivors-and-visits).
- A public join page with the maps, their state and a Join button, on its own port and separate from the dashboard. Off by default. See [Join page](docs/JOIN_PAGE.md).
- A map that somebody starts in the panel is now simply shown as running, instead of "Running, but not as expected".
- Mods and settings that are given through a variable under Startup are now recognized, also when the start command uses `${NAME}`. This needs Startup > Read on the map.

## 0.7.0

- Add **Restart** to the dashboard, for one map or for all running maps, with the same confirmation, player check and **Force** as Stop. Maps that are offline stay offline.
- Add a **Settings** page and the `settings` command: compare the game settings of all maps, see what differs from ARK's defaults, and find settings that are doubled or in the wrong file. Off until you allow it per map. See [Game settings](docs/GAME_SETTINGS.md).
- Change game settings from the Settings page or with `settings set`, for one or more maps, with a preview, a checked copy of the original and undo. Files are written only while a map is offline; for a running map the change waits for the next start by the controller. Needs `game_settings=write` per map and an extra permission. Settings of mods and stats can be changed when they are already in the file.
- Recognize crashes: when a map goes down that should be online, the activity log of the panel shows whether somebody stopped it. Optionally start it again, at most three times in six hours, with `crash_restart=on` per map. Off by default; needs health monitoring and the permission **Activity > Read**. See [Crashes](docs/HEALTH.md#crashes).
- Stop and Restart in the dashboard can warn players first and continue after 1 to 60 minutes. The page shows the remaining time and a Cancel button. Players also see when a countdown is cancelled, and warnings say minutes instead of seconds where that fits.
- Save game settings as a profile and apply it to other maps, with a preview and one undo per map. The list shows how much each map differs. See [Profiles](docs/GAME_SETTINGS.md#profiles).
- Several settings that change together give one event and one line, instead of one for each setting.
- One list of allowed players for all maps, on the new Players page or with `whitelist`. The controller writes it to ARK's exclusive join list while a map is offline, and refuses to turn that on for a map with an empty list. See [Allowed players](docs/PLAYERS.md).
- Keep console messages that are written at the same moment on separate lines.

## 0.6.0 — Memory, history and cluster insight

- Add a read-only Status page to the dashboard: version, mode, pending maintenance, protection, connected services and upcoming schedules. It replaces the empty Settings page.
- Move the program to the `app` folder. `controller.py` and `ark_setup.py` stay in the server root as start files, so the startup command and the setup command do not change.
- Move configuration to `config`, keys to `secrets` and data to `data`. The controller does this itself at its first start and refuses to choose between different versions of a file. `secrets` is excluded from panel backups.
- Add `update prepare rollback` for going back to 0.5.0.
- Remember operations and the wanted state of each map in `data/controller.sqlite3`. **Changed behavior:** autostart no longer starts a map that an operator or schedule stopped earlier; type `start` to bring it online. Maps that went down only because the controller stopped still start.
- An operation that was cut off, for example by a node restart, is reported at the next start together with the current state of the maps. It is never repeated.
- The dashboard shows players, CPU, memory and running time per map, the action that is running, the next scheduled action and maps that should be online but are not. Unavailable buttons explain why when you point at them.
- Add **Force** to the stop dialog of the dashboard, for when players are online or the player count is unknown. The maps are still saved first.
- Confirm a stop by typing `STOP` or `STOP ALL` instead of the name of the map; lowercase and Enter work too. A blocked stop now names the map and says whether players are online or the count is unknown.
- Recognize new ARK servers in the panel and report them once. `discover` lists them and `discover import ID NAME` adds one, disabled. Nothing is added automatically.
- Compare the maps with each other: cluster ID, transfer folder, overlapping ports, duplicate RCON addresses and wrong save files. Results are in `check` and on the Status page. See [Discovery](docs/DISCOVERY.md).
- `check` also reports an old world file of a running map and tests the backup bridge.
- Keep a history of actions, alerts and refused dashboard access for 90 days. The dashboard has a History page with a filter per map and for problems, and its activity feed continues after a restart. The console has `history`, `history events` and `history problems`.
- Repeated refused access to the dashboard sends one `web_denied` notification.
- Refuse to start a second controller on the same files.
- The dashboard page, style and script are ordinary files in `app/web`.
- The installer replaces the program as a whole and restores the previous version if that fails. The previous version is kept in one `pre-install.*.bak` folder. Upgrading from 0.5.0 and going back are both supported.
- The release tag now decides the version. The egg in the repository installs the newest stable release.
- For users of the backup bridge: `ark_integrations.py` is now in `app`. An installed bridge keeps working.
- Reorganize the plans for 0.6 to 1.0 into small releases, with a baseline of what 0.5.0 already offers.

## 0.5.0 — First stable release with guided setup and dashboard

- Same functionality as 0.5.0-rc.4. It combines the guided setup and `check`, the private dashboard with messages to players, updates that keep the maps running, health monitoring and Discord notifications.
- Read-only by default. The backup integration and the dashboard remain experimental.

## 0.5.0-rc.4

- Add a guided setup, `python3 ark_setup.py`: it asks for the panel, maps, RCON, Discord and dashboard settings, tests them and writes protected key files.
- Add `setup` to create missing key files without SSH, and `check` to test panel access, permissions, RCON, game query and key files without changing anything.
- Create `webui.key` automatically and make key files private at every start.
- Show a readable reason instead of a traceback when `controller.json` is invalid.
- Add a one-page quick start, an nginx example and a security policy. Console permission is no longer listed as required.
- Keep health alerts active for running maps after `update prepare` when `autostart` is off.

## 0.5.0-rc.3

- Report a newer controller version in the console, on the dashboard and through Discord. The daily check never installs anything and can be disabled with `update_check`. Add the `update check` command.
- Show the running version on the dashboard.
- Add `restart_failed` to the example Discord events.

## 0.5.0-rc.2

- Send a message to players on running maps with `broadcast all|alias|group MESSAGE` or from the web dashboard.
- Add the `version` command.
- Name the exact reason when the web dashboard cannot start, for example an invalid `webui.key`.

## 0.5.0-rc.1

- Install and update from GitHub Releases. The egg downloads a versioned, checksum-verified bundle, selected with the new `VERSION` variable. The bundle holds the installation logic, so later releases do not need a new egg.
- Add `update prepare` and `update cancel`. A prepared stop, restart or reinstall of the controller leaves every map in its current state and blocks other actions meanwhile.
- License the project under GPL-3.0.
- Add an optional, private [web dashboard](docs/WEB_UI.md) for Start, Save and Stop (#33). It is disabled by default.
- Refuse Stop from the dashboard while player awareness is disabled, and explain unavailable controls (#35).
- Retry failed start requests. Report every unfinished restart as `restart_failed` and keep health alerts active for its maps (#36).
- Keep the controller running when the optional web modules are missing (#38).
- Reject unlisted clients before allocating a thread, and bound web connections and total request time (#39).
- Name the source of each operation (`console`, `web`, `scheduler` or `autostart`) and log rejected web requests without their contents (#40).
- Show restart, maintenance and schedule failures on the dashboard (#41).
- Exclude `webui.key` and `webui.json` from Git (#37).
- Write restored worlds through one file descriptor, so a swapped file name cannot redirect a privileged write (#42).

## 0.4.0 — First production-targeted release

- Consolidate the tested 0.3.x development series: cluster and group operations, private RCON saves, stable world-file verification, player-aware scheduling and announced forced maintenance, health monitoring, Discord notifications, and optional authenticated backup integration.
- Staging acceptance included actual ASE maps: confirmed fresh world saves, independent backup creation, Epic player protection, scheduled deferred maintenance and manual announced forced restarts, including cancellation. Discord delivery and health recovery were observed.
- This release changes the version and release documentation only; the staging-tested implementation is unchanged. Deployment remains read-only by default and should be validated per installation.
- Steam-specific acceptance, real failure-injection tests and a full game-world or coordinated-cluster restore drill have not been independently completed. Keep existing backup safeguards; an archive verification is not a restore test.

## 0.3.6-dev — Announced manual forced maintenance

- Add delayed forced stop/restart with configurable default delay and warning milestones, plus status and cancellation in the controller console.
- Require successful RCON warning exchanges for every selected running map; missed/failed warnings or changed targets cancel the countdown without issuing new stop signals.
- Reserve the controller during a countdown, skip due scheduled jobs, and never replay a manual timer after controller restart. Presence is the only overridden safeguard; the existing save, backup and graceful shutdown gates still apply.
- Real client-visible warning and forced maintenance staging acceptance remain required (#29).

## 0.3.5-dev — Backup status and verification performance

- Bounded process-local archive verification cache using regular-file and sidecar inode/device/size/mtime/ctime/mode. Explicit `backup verify` bypasses cached results.
- Scope-specific on-demand retention; a newly published archive must pass verification before pruning. Invalid archives are preserved for investigation.
- Optional read-only watcher inventory per map and CrossARK store; distinct SHA-256 and legacy CRC counts, invalid and unavailable status, retention and latest archive timestamps. No restore or watcher mutation via bridge.
- First/cold scan and full verification still read archive bytes; restore requires fresh verification. Staging acceptance and actual ASE restore validation remain necessary.

## 0.3.4-dev — Scheduler and Discord reliability

- Claim all schedules matching a single sampled minute before executing any operation; independently track power intent changes per target map.
- Serialize due operations. Older pending power claims take precedence; within a due batch the first configured overlapping power job wins, and later overlapping jobs are explicitly skipped.
- Identify Controller, Discord and host HTTP clients with explicit User-Agent headers.
- Reject new Discord notifications during shutdown and drain accepted messages for at most five seconds; emit a `shutdown_failed` event for incomplete game shutdowns.
- Live Discord delivery and actual scheduled maintenance remain staging acceptance tests.

## 0.3.3-dev — Safe maintenance recovery

- Retry offline state polling until the stop deadline; aborted restarts explicitly report possibly offline maps and retain online restart intent for affected maps.
- Retry temporary post-RCON metadata observations without accepting an interrupted stability window; identity, authentication and timestamp regressions still fail closed.
- Repeat confirmed SaveWorld after pre-stop backup attempts; a failed final save blocks all new stop signals.
- Coordinated restarts require a full-roster offline archive, including disabled and unselected offline maps without powering them on. Refuse before stopping when any unselected map is not confirmed offline.
- Staging acceptance on real ASE eggs and both verification backends remains required.

## Host backup tools (development)

- Generalized legacy-compatible independent map/transfer watchers with configurable retention, source verification and SHA-256 sidecars.
- Host-only explicit world rollback with all-peer Docker/Panel offline checks and original safety copy; staged validation of coordinated bundles without automatic application.
- Separate systemd unit/configuration and migration guide; existing Node1 tools remain intact. No controller Egg behavior changes.

## 0.3.2-dev — Verified world-file saves

- Opt-in per-map SaveWorld verification through Panel file listing or authenticated host bridge metadata.
- Fresh baseline, positive RCON confirmation, bounded polling and stable-file checks; failure gates shutdown and backup operations.
- `save-status`, health summaries, events and verified source timestamps for backup freshness.
- Existing configurations are unchanged until enabled; real ASE acceptance tests remain necessary.

## 0.3.1-dev — Maintenance hardening

- Cancel stale pending operations when controller power intent, selected maps or maintenance policies change. Explicit preview and configurable player sample age.
- Backward-compatible Discord severity routing and per-destination pacing; respect extended rate limits.
- Backup retention scope summaries and expired spool cleanup; additional regression cases.

## 0.3.0-dev — Optional maintenance automation

- Fresh RCON player presence, fail-closed maintenance checks, countdown announcements and explicit player-only override.
- Calendar schedules with IANA timezone, deferral, durable occurrence claims and history.
- Authenticated host-side backup bridge, verified independent archives and optional coordinated offline full-roster restart backup.
- Outbound Discord event delivery, bounded retry and deduplication.
- All new features opt-in; existing backup watchers are unaffected. Live validation and restore drills remain required.

## 0.2.0-dev — Health monitoring

- Opt-in read-only resource polling, optional A2S_INFO query with challenge, metrics and cached status.
- In-process power intent, startup grace, stale samples, exponential backoff and debounced structured events.
- No automatic power recovery, player-based decisions or Discord delivery yet.

## 0.2.0-dev — Direct RCON save hotfix

- Fresh private-network RCON session per SaveWorld command; require exact positive ARK confirmation.
- Authentication/connection/response errors abort stops and restarts, no console fallback.
- Per-map protected RCON key files, timeouts and migration documentation.

## 0.2.0-dev — Cluster management

- Runtime map roster and named groups; per-map enable/disable.
- Validated Client API access for new/changed/enabled maps, without power signals.
- Serialized operations and configuration changes, atomic config writes and last-active configuration backup.
- Non-disruptive configuration reload, backwards-compatible with v0.1.0.
- Optional endpoint metadata for future health/player monitoring (no probes or RCON yet).

## 0.1.0 — 2026-12-26

- Initial generalized private preview of the ARK cluster controller Egg.
- Configurable API origin, map identifiers, save command, wait times and concurrency.
- Read-only initial configuration and secure key file.
- Two-stage pre-stop saves, no new stop signals on save failure, graceful stop verification and restart gating.
- Incomplete shutdown guard and mocked regression tests.
- Self-contained Egg generator with installation and operational documentation.

The predecessor was deployed on a real Pterodactyl 1.x panel. This generalized version is not yet a production-certified release; import and live power transitions require integration testing.
