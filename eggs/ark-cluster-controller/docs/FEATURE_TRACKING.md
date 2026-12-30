# Feature index and 0.5.0 baseline

What exists already and what is still missing, based on the 0.5.0 source and its automated tests. The order of work is in the [roadmap](ROADMAP.md); live status is in the [milestones](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/milestones).

**Partial** means that a useful part ships today. Build on that part instead of replacing it.

## 0.6

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#81](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/81) | Phase 0 baseline, gaps and release acceptance audit | Done in 0.6.0 | This table |
| [#83](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/83) | Runtime folder migration: installer and compatibility bootstrap | Missing | Flat files; installer already replaces files one by one and keeps backups |
| [#84](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/84) | Separate and protect controller configuration, secrets and persistent data | Partial | Key files are private (0600) and excluded from backups, but share the code folder |
| [#85](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/85) | Split embedded web UI assets from controller Python | Missing | HTML, CSS and JavaScript are Python strings |
| [#82](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/82) | Persistent operation journal, locks and crash reconciliation | Partial | The scheduler has a journal; desired map state is lost at a restart, except after `update prepare` |
| [#33](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/33) | Minimal local controller web interface | Partial | Start, Save, Stop, messages, activity and status; no resources or player counts |
| [#65](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/65) | Health alerts and audit log | Partial | Events with their source go to the console, dashboard and Discord; the history is lost at a restart |
| [#54](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/54) | Map inventory and discovery | Partial | The guided setup lists panel servers; no periodic comparison |
| [#59](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/59) | Cluster health validator | Partial | `check` tests access, permissions, RCON, query and keys; not CrossARK or ports |
| [#23](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/23) | Progress between SaveWorld and stop can be lost | Partial | Extra save after a backup; without a backup a stop follows the save after `save_wait_seconds` |

## 0.7

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#95](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/95) | Per-server configuration profiles and cluster-wide ASE game settings editor | Missing |  |
| [#61](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/61) | Shared configuration profiles | Missing | Includes #57 |
| [#56](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/56) | Crash detection and recovery | Partial | Health monitoring alerts; no automatic restart |
| [#62](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/62) | Transfer safety checks | Missing | Documentation only |
| [#55](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/55) | Graceful map operations | Partial | Save before stop, locks, retries and failure events exist; includes #60 |

## 0.8

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#13](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/13) | Verify SaveWorld using world-file modification monitoring | Partial | Save file verification exists; no manifest per snapshot |
| [#5](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/5) | Backup integration with world and CrossARK restore points | Partial | Coordinated offline snapshots exist through the bridge |
| [#66](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/66) | Safe restore workflow | Partial | `ark_restore.py` restores one world on the node |
| [#67](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/67) | Retention policies | Partial | Fixed number per scope |
| [#68](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/68) | Backup integrity checks | Partial | SHA-256 with cache and full check on request |

## 0.9

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#70](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/70) | Central mod inventory | Missing |  |
| [#71](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/71) | Safe mod deployment | Missing |  |
| [#72](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/72) | Mod version monitoring | Missing |  |
| [#73](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/73) | Cluster-wide mod policies | Missing |  |
| [#74](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/74) | Game server update management | Missing |  |
| [#3](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/3) | Player-aware maintenance and safe shutdown policies | Partial | Player checks, deferral and warnings exist |
| [#29](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/29) | Delayed forced stop/restart with in-game warnings | Partial | Countdown with warnings and cancellation exists |
| [#76](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/76) | Player activity dashboard | Missing | Current count only |
| [#78](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/78) | Scheduled operating modes | Partial | Weekly schedules exist |
| [#79](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/79) | Role-based access | Missing | One administrator |

## 1.0

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#58](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/58) | Map hibernation | Missing |  |
| [#69](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/69) | Offsite backups | Missing |  |
| [#86](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/86) | v1.0 staging, recovery and upgrade certification | Missing |  |

## Parked

| Issue | Feature | In 0.5.0 | Notes |
| --- | --- | --- | --- |
| [#63](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/63) | Map switch workflow | Missing |  |
| [#64](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/64) | Transfer activity tracking | Missing |  |
| [#75](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/75) | Mod removal impact analysis | Missing |  |
| [#77](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/77) | Discord integration | Partial | Outgoing notifications exist |
| [#80](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/issues/80) | Hosting provider abstraction | Missing |  |

Evidence from real servers is in [STAGING_ACCEPTANCE.md](STAGING_ACCEPTANCE.md). An issue or an automated test alone does not prove that a function is safe on real maps.
