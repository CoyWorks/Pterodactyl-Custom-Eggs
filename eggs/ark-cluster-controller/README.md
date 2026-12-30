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
- **[Discord notifications](docs/DISCORD.md)** for health, maintenance, backups and updates.
- **[Backups](docs/BACKUP.md) (experimental):** verified restore points through a separate service on the node.
- **Safe to try:** read-only until you activate it, with a limited API account and no root or Docker access.
- **Easy updates:** reports new versions and updates while the maps keep running.

## Planned v1.0.0 development

The stable v0.5.0 controller remains the baseline. Development of v1.0 is tracked in the proposed [roadmap](docs/ROADMAP.md), [feature issue index](docs/FEATURE_TRACKING.md), [architecture](docs/ARCHITECTURE_V1.md), and [safe runtime storage migration](docs/STORAGE_LAYOUT.md). **These are planning documents; they do not imply that v1.0 features or folder migrations have shipped.**

## Quick links

- [Quick start](docs/QUICKSTART.md)
- [Releases with the importable egg](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases)
- [SaveWorld file verification](docs/SAVE_VERIFICATION.md)
- [Direct RCON saves and migration](docs/RCON.md)
- [Installation and updating](docs/INSTALLATION.md)
- [Staging acceptance and release gates](docs/STAGING_ACCEPTANCE.md)
- [Player awareness and scheduled maintenance](docs/MAINTENANCE.md)
- [Backup bridge and restore points](docs/BACKUP.md)
- [Standalone host backup and restore tools](backup/host_tools/README.md)
- [Discord notifications](docs/DISCORD.md)
- [Health monitoring](docs/HEALTH.md)
- [Configuration and security](docs/CONFIGURATION.md)
- [Console commands](docs/COMMANDS.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md) and [upgrading older versions](docs/UPGRADING.md)
- [ARK CrossARK considerations](docs/CROSSARK.md)

## Development

From this directory:

```sh
python3 -m unittest discover -s tests -v
python3 build_egg.py --check
```

Run `python3 build_egg.py` after changing the version or the egg itself. The egg downloads a versioned, checksum-verified bundle from GitHub Releases during installation; while running, it only checks GitHub once a day for a newer version, which can be disabled.

To publish a release:

1. Set `CONTROLLER_VERSION` in `ark_integrations.py`, run `build_egg.py`, and update the changelog.
2. Merge, then push a tag that names the egg and version, such as `ark-cluster-controller-v0.5.0` (`python3 build_egg.py --tag` prints it), or create the release with that new tag on the GitHub website. The release workflow tests the source, builds the files and publishes them.

Versions with a hyphen, such as `v0.5.0-rc.1`, become pre-releases and are never installed by `latest`. The installer looks only at releases of this egg, so other eggs in this repository can have their own versions. The egg in the repository installs the version it was built for, so it works only after that release is published.

**Important:** A confirmed World Saved RCON response is not proof of durable disk storage. The delay is a best-effort settling period; the target server's normal shutdown must also perform its own save. No console fallback is used. This controller never issues a kill signal to a managed server.
