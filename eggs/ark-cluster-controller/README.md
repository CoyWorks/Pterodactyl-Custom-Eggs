# ARK Cluster Controller

A lightweight Pterodactyl server that operates other servers through the **Client API** and private RCON for verified saves. It runs no game server, requires no Docker socket or root privileges and uses only Python's standard library.

**Current release: v0.4.0** — tested on an isolated ASE/Pterodactyl staging cluster. See the [changelog](CHANGELOG.md) for acceptance scope and remaining validation.

## Features

- Optional per-map world-file verification after confirmed SaveWorld, with stable-file checks and fail-closed shutdown gating.

- Opt-in player-aware stop/restart and scheduled operations with a persistent execution journal.
- Optional authenticated backup bridge with verified restore points and coordinated offline snapshots.
- Optional outbound Discord notifications for health, maintenance and backup events.

- Optional read-only health monitoring: container resources, ARK query reachability, debounced health events.
- Add, edit, disable and remove local map entries, and manage named groups from the console.
- Validate and reload configuration without power operations; keep a previous configuration file.
- Start and gracefully stop multiple game servers from one console.
- Restart selected servers as a group, waiting for all selected servers to reach offline before starting them again.
- Require an explicit World Saved RCON confirmation from every selected running server before issuing any new stop signal.
- Abort the entire pre-stop phase if any target cannot be saved.
- Configurable per-server save command, wait time, parallelism and shutdown timeout.
- Read-only by default; dedicated, least-privilege API account.
- Detect an incomplete controller shutdown and block automatic startup until reviewed.

## Quick links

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
- [Troubleshooting and migration](docs/TROUBLESHOOTING.md)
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

## Optional private web dashboard

An experimental, opt-in browser interface for Start, Save and Stop is described in [Private web dashboard](docs/WEB_UI.md). Advanced operations remain in the controller console.
