# Feature index and 0.5.0 baseline

What exists already and what is still missing, based on the 0.5.0 source and its automated tests. The order of work is in the [roadmap](ROADMAP.md); live status is in the [milestones](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/milestones).

**Partial** means that a useful part ships today. Build on that part instead of replacing it.

## 0.6

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#81](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/81) | Phase 0 baseline, gaps and release acceptance audit | Done after 0.5.0 | This table |
| [#83](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/83) | Runtime folder migration: installer and compatibility bootstrap | Done after 0.5.0 | Program in `app/` |
| [#84](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/84) | Separate and protect controller configuration, secrets and persistent data | Done after 0.5.0 | `config/`, `secrets/` and `data/`, with migration and rollback |
| [#85](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/85) | Split embedded web UI assets from controller Python | Done after 0.5.0 | Ordinary files in `app/web/` |
| [#82](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/82) | Persistent operation journal, locks and crash reconciliation | Done after 0.5.0 | SQLite journal; interrupted work is reported, never repeated |
| [#33](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/33) | Minimal local controller web interface | Done after 0.5.0 | Mod information follows with the mod features (0.9) |
| [#65](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/65) | Health alerts and audit log | Done after 0.5.0 | 90 days in SQLite; History page and `history` commands |
| [#54](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/54) | Map inventory and discovery | Done after 0.5.0 | `discover`; import is explicit and disabled |
| [#59](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/59) | Cluster health validator | Done after 0.5.0 | Part of `check` and the Status page; the storage behind the transfer folder cannot be checked |
| [#23](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/23) | Progress between SaveWorld and stop can be lost | Partial | Extra save after a backup; without a backup a stop follows the save after `save_wait_seconds` |

## 0.7

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#95](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/95) | Per-server configuration profiles and cluster-wide ASE game settings editor | Partial, after 0.6.0 | Reading, comparing, changing and profiles |
| [#61](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/61) | Shared configuration profiles | Done after 0.6.0 | Named sets of settings, differences per map; no revisions, pinning or layers |
| [#56](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/56) | Crash detection and recovery | Done after 0.6.0 | Crash or deliberate stop from the activity log; limited automatic start per map |
| [#62](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/62) | Transfer safety checks | Parked | Documentation only |
| [#55](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/55) | Graceful map operations | Partial | Save before stop, locks, retries, failure events and a countdown in the dashboard; includes #60 |

## 0.8

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#13](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/13) | Verify SaveWorld using world-file modification monitoring | Partial | Save file verification exists; no manifest per snapshot |
| [#5](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/5) | Backup integration with world and CrossARK restore points | Partial | Coordinated offline snapshots exist through the bridge |
| [#66](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/66) | Safe restore workflow | Done after 0.7.0 | Restore of one map with check and safety backup; no drill in which ARK loads the world |
| [#67](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/67) | Retention policies | Done after 0.7.0 | Newest, daily and weekly, after a new checked backup |
| [#68](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/68) | Backup integrity checks | Done after 0.7.0 | Checksum and full read of every backup |

## 0.9

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#70](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/70) | Central mod inventory | Done after 0.7.0 | List per map with differences; no installation |
| [#71](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/71) | Safe mod deployment | Done after 0.8.0 | Through the Startup variable; the map downloads the mods itself. Backup before a removal, undo per map |
| [#72](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/72) | Mod version monitoring | Done after 0.7.0 | Update dates from Steam and an optional notice |
| [#73](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/73) | Cluster-wide mod policies | Done after 0.8.0 | One ordered list with maps per mod; shows maps that differ. No prohibited mods |
| [#74](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/74) | Game server update management | Done after 0.8.0 | Version per map and a restart only when needed; never reinstalls |
| [#3](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/3) | Player-aware maintenance and safe shutdown policies | Partial | Player checks, deferral and warnings exist |
| [#29](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/29) | Delayed forced stop/restart with in-game warnings | Partial | Countdown with warnings and cancellation, also in the dashboard |
| [#76](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/76) | Player activity dashboard | Done after 0.7.0 | Survivors per map; optional visits and play time, no charts |
| [#111](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/111) | Hint when a player joins another map than last time | Done after 0.7.0 | Private message, based on the save files |
| [#112](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/112) | Public join page for the cluster | Done after 0.7.0 | Separate read-only page; joining with a real client still to be checked |
| [#116](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/116) | One player list for all maps | Done after 0.6.0 | Written to the exclusive join list of every map |
| [#78](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/78) | Scheduled operating modes | Done after 0.8.0 | Opening hours and modes on top of the weekly schedules |
| [#79](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/79) | Role-based access | Done after 0.8.0 | Three roles for the dashboard, per map; not for the console or Discord |

## 1.0

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#58](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/58) | Map hibernation | Done after 0.9.0 | Stop after a time without players; wakes with Start. No check of transfers, because uploads stay in the shared folder |
| [#69](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/69) | Offsite backups | Done after 0.9.0 | Second copy in S3 storage, read back, own retention and restore. Not encrypted by the controller; the CrossARK folder is not included |
| [#86](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/86) | v1.0 staging, recovery and upgrade certification | Missing |  |

## Parked

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#63](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/63) | Map switch workflow | Missing |  |
| [#64](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/64) | Transfer activity tracking | Missing |  |
| [#75](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/75) | Mod removal impact analysis | Missing |  |
| [#77](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/77) | Discord integration | Done after 0.9.0 | Notifications, and a bot with status, join, players, start, ask, stop, restart and save, with a table of roles per action. No backup or restore |
| [#80](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/80) | Hosting provider abstraction | Missing |  |

Evidence from real servers is in [STAGING_ACCEPTANCE.md](STAGING_ACCEPTANCE.md). An issue or an automated test alone does not prove that a function is safe on real maps.
