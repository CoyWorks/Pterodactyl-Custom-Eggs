# Installation

## Prerequisites

- Pterodactyl Panel and Wings 1.x with working Client API and Docker.
- At least one configured game server with an appropriate graceful stop command. For ARK, the console should accept `saveworld`.
- HTTPS access from the controller container to your own panel (including valid TLS, DNS and any LAN hairpin routing needed).

## Install the Egg

1. Download `egg-ark-cluster-controller.json` from the [releases page](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases); choose a release named **ARK Cluster Controller**. The egg downloads the matching release bundle from GitHub during installation and verifies its SHA-256 checksum, so the node needs outgoing HTTPS access to GitHub.
2. In Admin → Nests, create or select a suitable service nest, then Import Egg.
3. Create a server using **ARK Cluster Controller**. Suggested starting resources: 128 MiB memory, 10–25% CPU, 256 MiB disk, no databases or additional allocations. Pterodactyl requires a primary allocation; use an unused internal dummy port. No public game port or firewall forwarding is necessary.
4. Keep Start Server when Installed off until you configure it. The installer writes the controller modules, creates a disabled `controller.json` example if absent, and excludes `api.key` from ordinary Pterodactyl backups via `.pteroignore`.
5. Edit `controller.json` with your own panel HTTPS origin, aliases and eight-character server identifiers. Leave `enabled: false`.

## Dedicated Client API account

1. Create a **non-admin** panel account. Use a valid email address you control, or a deliberately non-deliverable placeholder only when supported and you can manage the password securely.
2. For every managed server, invite that account as a subuser with exactly Control → Console, Start and Stop. Restart is implemented by stop then start; the separate restart permission is not needed. Some panel versions implicitly grant websocket connection for subusers.
3. Sign in as the service account and create a Client API key via Account → API Credentials. Do not use an administrative Application API key.
4. Store the key as the only line of `api.key` in the controller server directory. Do not paste it into logs, issues, startup strings or GitHub.

On the Wings host, as an authorized administrator, after substituting your **controller** server's full UUID:

```bash
(
  set -e
  umask 077
  DIR="/var/lib/pterodactyl/volumes/CONTROLLER_UUID"
  test -f "$DIR/controller.py"
  read -rsp "Client API key: " API_KEY
  echo
  test -n "$API_KEY"
  printf '%s\n' "$API_KEY" > "$DIR/api.key"
  chown --reference="$DIR/controller.py" "$DIR/api.key"
  chmod 600 "$DIR/api.key"
)
```

Use the actual Wings data directory if customized. Do not grant the service account file access to other servers. Restrict access to the controller console and files to trusted administrators.

## Provision direct RCON

Before enabling live control, follow [Direct RCON saves](RCON.md) to configure map endpoints and protected key files. Without a verified RCON response the controller refuses to stop a running map. Do not expose RCON to the public internet.

## Verify and activate

1. Start the controller in read-only mode. Verify the console says READ-ONLY TEST and use `status all`. Both running and offline states are valid; HTTP errors are not.
2. Verify the target server's console save and graceful shutdown independently during a maintenance window. Check that the actual world save files are updated.
3. Stop the controller while it is still in read-only mode. Edit `controller.json` and set `enabled: true`. If you want manual control only, set `autostart: false`.
4. Start the controller. With autostart enabled it starts configured offline game servers; already running or starting servers are skipped. Use `status all` for current state.
5. On non-production servers, test `save all`, `stop all`, `start all`, `restart all`, and the top-level Panel Stop and Restart buttons. Verify Wings' stop timeout is long enough for the saves, optional backup, actual target shutdown and the up-to-five-second Discord drain.

Do not enable on an active production cluster until these behaviors have been verified.

## Updating

**Always run `update prepare` before Reinstall.** Pterodactyl gives a running server 10 seconds to stop before it kills the process. That is too short to save and stop the maps, so an unprepared shutdown would be cut off halfway.

This procedure keeps the game maps running:

1. Under **Startup**, set **Controller version** to the release you want, for example `v0.5.0`. To roll back, choose an older release that has downloadable bundles (v0.5.0-rc.1 or later).
2. Run `update prepare` in the controller console and wait for `UPDATE PREPARED`.
3. Within 10 minutes, click **Settings → Reinstall Server**. Configuration, keys and scheduler state are kept. Changed modules are saved as `*.pre-install.*.bak`.
4. Start the controller and check `Controller version` in the first console line. If it still shows the old version, open the installation log: a failed download or checksum leaves the installed files unchanged.

While an update is prepared, all other actions are blocked, including schedules, delayed maintenance and the web dashboard. Schedules that become due are skipped, not repeated. The preparation ends after 10 minutes or with `update cancel`; stopping the controller then stops the maps again as usual.

After the update, autostart is skipped once, so a map that was offline stays offline. Running maps are monitored as before. If the controller is not started within an hour, normal autostart applies. The same command also allows a controller-only Stop or Restart.

`latest` installs the newest stable release of this egg at the moment of the reinstall; it never updates by itself.

### From a version without `update prepare`

Set `enabled: false` in `controller.json` and run `config reload`. After it reports `READ-ONLY TEST`, stop the controller; this does not stop any map. Update, start the controller, set `enabled: true` and run `config reload` again.

An egg from before 0.5.0 contains its own source and has no version setting. Import the new egg into the existing one once (Admin → Nests → the egg → Import), then follow the steps above.

## Upgrade from 0.1.0

Back up the controller's existing source, configuration and key securely before upgrading. Keep `controller.json` and `api.key` on the existing instance; the old map entries are enabled by default. Import the updated Egg and follow your panel's supported reinstall/update procedure only during a maintenance window: stopping a live controller can stop managed maps. Alternatively a trusted administrator can replace `controller.py` while the controller is offline. Verify the roster with `map list` and `group list` in read-only mode first. No runtime roster edit requires reimporting the Egg.

## Upgrade to 0.3.0-dev

The updated installer preserves the current configuration and key files and installs all controller modules. When updating manually, copy the complete set listed under [Manual upgrade to 0.5.0](#manual-upgrade-to-050) together while the controller is offline. Back up these files and `scheduler-state.json` before upgrading. Existing configuration continues to work; new sections default off. Review [maintenance](MAINTENANCE.md), [backup](BACKUP.md) and [Discord](DISCORD.md) separately, then enable only tested features. Do not reinstall or stop an active live controller without checking the game shutdown behavior.

## Upgrade to 0.3.2-dev

The installer additionally installs `ark_save_verification.py`; copy all controller modules together for manual upgrades. Preserve the existing configuration and protected keys. Enable [SaveWorld verification](SAVE_VERIFICATION.md) individually after testing the chosen backend. If using the bridge, upgrade its script and adjacent integration module together before enabling the new metadata operation.

## Manual upgrade to 0.5.0

Use this only if the node cannot reach GitHub. Copy the files from the release bundle. For a manual upgrade, copy all seven modules together while the controller is offline:

- `controller.py`
- `ark_maintenance.py`
- `ark_integrations.py`
- `ark_save_verification.py`
- `ark_updates.py`
- `ark_web.py`
- `ark_web_assets.py`

The last two provide the optional [web dashboard](WEB_UI.md). Without them the controller keeps running and reports that the web interface is unavailable. The other five are required.
