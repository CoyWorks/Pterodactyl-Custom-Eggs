# How it is built

For people who want to read or change the code. Operators do not need this page.

## Principles

- **Pterodactyl is the source of truth.** The controller reads the real state from the panel and never fights an action that somebody does there.
- **Unknown is never safe.** No answer about players, a save or a backup counts as "no": the map stays on.
- **Save first.** No map gets a stop signal before every selected running map has confirmed its save. Force skips only the player check.
- **Nothing is repeated.** An action that was cut off is reported and not done again.
- **Few rights.** A normal panel account, no root, no Docker, no Kill.
- **Standard library only.** Python 3.12 or newer.

## Parts

```text
Dashboard   Console   Discord bot   Schedules   Sleep   Crash recovery
     \         \           |            |         /         /
                one lock, one operation at a time
                             |
     player check -> save -> backup -> stop / start -> history
            |                    |
     Panel (Client API)     Game (private RCON, query)
```

| File in `app/` | Work |
| --- | --- |
| `ark_controller.py` | Panel API, RCON, operations, health, console, start and stop of the controller |
| `ark_maintenance.py`, `ark_schedules.py` | Player check, countdown, schedules, modes |
| `ark_save_verification.py` | Proof that the world file is new and stable |
| `ark_backups.py`, `ark_offsite.py`, `ark_integrations.py` | Backups with the panel, copies in S3 storage, and the bridge on the node with notifications |
| `ark_journal.py` | History and wanted state in SQLite |
| `ark_recovery.py`, `ark_sleep.py` | Start after a crash, stop when nobody plays |
| `ark_settings*.py`, `ark_profiles.py` | Game settings and profiles |
| `ark_mods.py`, `ark_mod_list.py`, `ark_game.py` | Mods and versions |
| `ark_player_list.py`, `ark_activity.py` | Allowed players, visits and survivors |
| `ark_discord_bot.py` | Commands from Discord |
| `ark_web.py`, `ark_access.py`, `web/` | Dashboard and its users |
| `ark_join.py` | Public join page, on its own port |
| `ark_inventory.py`, `ark_setup.py`, `ark_updates.py`, `ark_paths.py` | Discovery, setup and `check`, update check, folders |

## Files

```text
/home/container/
  controller.py, ark_setup.py   start files
  app/                          the program; replaced as a whole by an update
  config/                       controller.json and other settings
  secrets/                      keys, readable only by the controller
  data/                         history, schedule state and markers
  pre-install.*.bak/            the previous version of the program
```

- `ark_paths.py` is the only place that knows the folders. Use `locate(root, name)`.
- `install.sh` prepares the complete version first and puts the previous one back when a step fails. It never changes settings, keys or data.
- The service and tools under `backup/` run on the node and are not part of the egg.

## Changing something

1. Add a new file to `MODULES` in `build_egg.py`, and run `python3 build_egg.py` after a change of the egg.
2. Add a test. Tests use simulated panels and maps and never touch a real server.
3. Update the guide and the changelog in the same change.
4. Never write keys, signed addresses or player IDs to the console, history or errors.
