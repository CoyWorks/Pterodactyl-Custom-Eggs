# Installation

New here? Follow the one-page [quick start](QUICKSTART.md). This page explains the same steps in more detail.

## Prerequisites

- Pterodactyl Panel and Wings 1.x with working Client API and Docker.
- At least one configured game server with an appropriate graceful stop command. For ARK, RCON must be enabled.
- HTTPS access from the controller container to your own panel (including valid TLS, DNS and any LAN hairpin routing needed).

## Install the Egg

1. Download `egg-ark-cluster-controller.json` from the [releases page](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases); choose a release named **ARK Cluster Controller**. The egg downloads the matching release bundle from GitHub during installation and verifies its SHA-256 checksum, so the node needs outgoing HTTPS access to GitHub.
2. In Admin → Nests, create or select a suitable service nest, then Import Egg.
3. Create a server using **ARK Cluster Controller**. Suggested starting resources: 128 MiB memory, 10–25% CPU, 256 MiB disk, no databases or additional allocations. Pterodactyl requires a primary allocation; use an unused internal dummy port. No public game port or firewall forwarding is necessary.
4. Keep Start Server when Installed off until you configure it. The installer writes the program, creates a disabled `config/controller.json` example if absent, and excludes `secrets/` from ordinary Pterodactyl backups via `.pteroignore`.
5. Edit `config/controller.json` with your own panel HTTPS origin, aliases and eight-character server identifiers. Leave `enabled: false`.

## Dedicated Client API account

1. Create a **non-admin** panel account. Use a valid email address you control, or a deliberately non-deliverable placeholder only when supported and you can manage the password securely.
2. For every managed server, invite that account as a subuser with exactly Control → Start and Stop. Add File → Read only for [save verification](SAVE_VERIFICATION.md) through the panel. Console permission is not needed. Optional functions need more on the maps where you use them; the table below lists them. Restart is implemented by stop then start; the separate restart permission is not needed. Some panel versions implicitly grant websocket connection for subusers.

   | Function | Extra permission |
   | --- | --- |
   | [Save verification](SAVE_VERIFICATION.md), mods, survivors | File → Read, Read Content |
   | [Changing settings](GAME_SETTINGS.md) and the [player list](PLAYERS.md) | File → Create (also Read, Read Content) |
   | [Backups and restore](PANEL_BACKUPS.md) | Backup → Create, Read, Delete, Download, Restore |
   | [Restore from a copy outside the node](OFFSITE_BACKUPS.md) | File → Create, Delete |
   | [Changing mods](MODS.md) | Startup → Read, Update |
   | [Cause of a crash](HEALTH.md#crashes) | Activity → Read |

   `check` names a permission that is missing.

3. Sign in as the service account and create a Client API key via Account → API Credentials. Do not use an administrative Application API key.
4. Store the key as the only line of `secrets/api.key` under **Files**. Do not paste it into logs, issues, startup strings or GitHub.

The guided setup stores this key and the RCON passwords for you. Run it on the node while the controller is running:

```sh
docker exec -it CONTROLLER_UUID python3 ark_setup.py
```

Without SSH, type `setup` in the controller console and fill in the empty files it creates under **Files**. The controller makes key files private at every start.

Do not grant the service account access to other servers. Restrict access to the controller console and files to trusted administrators.

## Provision direct RCON

Before enabling live control, follow [Direct RCON saves](RCON.md) to configure map endpoints and protected key files. Without a verified RCON response the controller refuses to stop a running map. Do not expose RCON to the public internet.

## Verify and activate

1. Start the controller in read-only mode. Verify the console says READ-ONLY TEST and run `check`. Fix every `FAIL` line.
2. Verify the target server's console save and graceful shutdown independently during a maintenance window. Check that the actual world save files are updated.
3. Stop the controller while it is still in read-only mode. Edit `config/controller.json` and set `enabled: true`. If you want manual control only, set `autostart: false`.
4. Start the controller. With autostart enabled it starts configured offline game servers, except those stopped on purpose earlier; already running or starting servers are skipped. Use `status all` for current state.
5. On non-production servers, test `save all`, `stop all`, `start all`, `restart all`, and the top-level Panel Stop and Restart buttons. Verify Wings' stop timeout is long enough for the saves, optional backup, actual target shutdown and the up-to-five-second Discord drain.

Do not enable on an active production cluster until these behaviors have been verified.

## Updating

**Always run `update prepare` before Reinstall.** Pterodactyl gives a running server 10 seconds to stop before it kills the process. That is too short to save and stop the maps, so an unprepared shutdown would be cut off halfway.

This procedure keeps the game maps running:

1. Under **Startup**, set **Controller version** to the release you want, for example `v1.0.0`. For an earlier version, read [Going back](UPGRADING.md#going-back) first.
2. Run `update prepare` in the controller console and wait for `UPDATE PREPARED`.
3. Within 10 minutes, click **Settings → Reinstall Server**. Configuration, keys and scheduler state are kept. The previous version is saved in a `pre-install.*.bak` folder, with a copy of `config/` and `data/`, which you may delete once the new version works.
4. Start the controller and check `Controller version` in the first console line. If it still shows the old version, open the installation log: a failed download or checksum leaves the installed files unchanged.

While an update is prepared, all other actions are blocked, including schedules, delayed maintenance and the web dashboard. Schedules that become due are skipped, not repeated. The preparation ends after 10 minutes or with `update cancel`; stopping the controller then stops the maps again as usual.

After the update, autostart is skipped once, so a map that was offline stays offline. Running maps are monitored as before. If the controller is not started within an hour, normal autostart applies. The same command also allows a controller-only Stop or Restart.

`latest` installs the newest stable release of this egg at the moment of the reinstall; it never updates by itself.

For nodes without access to GitHub, see [Manual upgrade](UPGRADING.md).

`update prepare` is remembered only when the controller stops normally. If it is killed before that, the next start is an ordinary one: running maps are left alone, but maps that should be online and are offline are started. Do you work on the files of a map meanwhile, then stop that map with the controller first, so that it stays offline.
