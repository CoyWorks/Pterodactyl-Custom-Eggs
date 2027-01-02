# ARK Cluster Controller

A lightweight Pterodactyl server that operates other servers through the **Client API** and private RCON for verified saves. It runs no game server, requires no Docker socket or root privileges and uses only Python's standard library.

![Dashboard](docs/images/dashboard.png)

**New here? Follow the [quick start](docs/QUICKSTART.md).** The newest version is on the [releases page](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases); see the [changelog](CHANGELOG.md) for what changed.

## Features

- **Save before stop:** no map is stopped until every selected running map has confirmed its save. Optional [file verification](docs/SAVE_VERIFICATION.md) checks the world file as well.
- **One console for all maps:** start, stop, restart and save single maps, groups or the whole cluster.
- **[Dashboard](docs/WEB_UI.md):** Start, Save, Stop and messages to players from your browser. Private and optional.
- **[Player protection and schedules](docs/MAINTENANCE.md):** wait for players to leave, warn them in the game, and restart at fixed times.
- **[Health monitoring](docs/HEALTH.md):** notice maps that are down or no longer respond.
- **[Discord notifications](docs/DISCORD.md)** for health, maintenance, backups and updates, and a **[Discord bot](docs/DISCORD_BOT.md)** with rights per role.
- **[Backups](docs/PANEL_BACKUPS.md):** made with the panel, read back, cleaned up and restored from the dashboard, with optional [copies outside the node](docs/OFFSITE_BACKUPS.md).
- **[Game settings](docs/GAME_SETTINGS.md), [mods](docs/MODS.md) and [allowed players](docs/PLAYERS.md)** for all maps in one place.
- **[Sleep when empty](docs/SLEEP.md):** maps stop when nobody plays, and start again from the dashboard or Discord.
- **Safe to try:** read-only until you activate it, with a limited API account and no root or Docker access.
- **Easy updates:** reports new versions and updates while the maps keep running.

## Guides

**Start:** [quick start](docs/QUICKSTART.md) · [installation and updating](docs/INSTALLATION.md) · [configuration](docs/CONFIGURATION.md) · [RCON](docs/RCON.md) · [commands](docs/COMMANDS.md) · [troubleshooting](docs/TROUBLESHOOTING.md)

**Every day:** [dashboard](docs/WEB_UI.md) · [dashboard users](docs/USERS.md) · [schedules](docs/SCHEDULES.md) · [player protection and countdowns](docs/MAINTENANCE.md) · [sleep when empty](docs/SLEEP.md) · [day, rain and fog](docs/DAYTIME.md)

**Maps:** [health and crashes](docs/HEALTH.md) · [discovery and cluster check](docs/DISCOVERY.md) · [game settings](docs/GAME_SETTINGS.md) · [mods](docs/MODS.md) · [game updates](docs/GAME_UPDATES.md) · [players](docs/PLAYERS.md) · [CrossARK](docs/CROSSARK.md)

**Worlds:** [save verification](docs/SAVE_VERIFICATION.md) · [backups and restore](docs/PANEL_BACKUPS.md) · [copies outside the node](docs/OFFSITE_BACKUPS.md) · [backup service on the node](docs/BACKUP.md) · [host tools](backup/host_tools/README.md)

**Community:** [Discord bot](docs/DISCORD_BOT.md) · [Discord notifications](docs/DISCORD.md) · [join page](docs/JOIN_PAGE.md)

**Background:** [what was tested](docs/TESTING.md) · [how it is built](docs/ARCHITECTURE.md) · [manual upgrade](docs/UPGRADING.md)

## Development

From this directory:

```sh
python3 -m unittest discover -s tests -v
python3 build_egg.py --check
```

The program is in `app/`, with the dashboard files in `app/web/`. `controller.py` and `ark_setup.py` are small start files. Add a new file to `MODULES` in `build_egg.py`, and run `python3 build_egg.py` after changing the egg itself. During installation the egg downloads a versioned, checksum-verified bundle from GitHub Releases; while running, it only checks GitHub once a day for a newer version, which can be disabled.

Changes are collected on `main` and described under `Unreleased` in the changelog. To publish a release or a release candidate, create a release on the GitHub website with a new tag that names the egg and version, such as `ark-cluster-controller-v1.0.0-rc.1`. The tag decides the version; no source change is needed. The release workflow tests the source, builds the files and adds them to the release. After a stable release, rename `Unreleased` in the changelog to that version.

Versions with a hyphen, such as `v1.0.0-rc.1`, become pre-releases and are never installed by `latest`. The installer looks only at releases of this egg, so other eggs in this repository can have their own versions. A published egg installs its own version; the egg in the repository installs `latest`.

**Important:** A confirmed World Saved RCON response is not proof of durable disk storage. The delay is a best-effort settling period; the target server's normal shutdown must also perform its own save. No console fallback is used. This controller never issues a kill signal to a managed server.
