# Private web dashboard (experimental)

![Dashboard with two running maps, a message box and recent activity](images/dashboard.png)

The optional dashboard runs inside the existing controller process. It exposes Start, Save and Stop for enabled maps and the cluster, and can show a message to players on running maps. It shares the same controller locks, player gates and verified pre-stop saves. A message is limited to one validated line for the game's `Broadcast` command. No other console or RCON commands, force controls, or configuration editing are exposed. Each map shows its state, players, CPU, memory and running time. A dash means unknown. Values disappear when the last observation is too old. Players are counted over RCON about once a minute while the player check is on; point at the number to see when. The count is for information only: before every stop the controller asks the game again. A map that should be online but is not says "Should be online".

The Status page shows the version, mode, protection, connected services and upcoming schedules; it changes nothing and shows no addresses, server IDs or keys. Activity shows the latest events and continues after a restart. The History page goes back 90 days, with a filter per map and one for warnings and errors.

## Local test

Use an isolated test controller first. Web access is disabled unless `config/webui.json` is created and the controller process starts again. Enable health monitoring in `config/controller.json`: unknown or stale map state disables the relevant controls. Set `players.enabled` to `true` as well: the dashboard refuses Stop while player awareness is disabled, because it cannot check for connected players.

```json
{"enabled": true, "bind": "127.0.0.1", "port": 65004, "origin": "http://127.0.0.1:65004", "allowed_clients": ["127.0.0.1"]}
```

The controller creates `secrets/webui.key` with a random password when it starts, or when you run `setup`. Read it under **Files** and store it in a password manager; the username is `admin`. To replace the password, delete the file and restart the controller. A password of your own choice is refused. Keep the key out of Git and panel backup exports. The listener accepts HTTP only on loopback; a browser outside this container cannot directly reach that listener.

## LAN access

Use a private HTTPS reverse proxy with an appropriate Pterodactyl allocation, exact private proxy source IP in `allowed_clients`, `bind` matching the container listener (typically `0.0.0.0`), and the exact HTTPS browser origin. Preserve the browser Host header, never expose the upstream plaintext port publicly, and firewall access to trusted LAN/VPN clients. The application rejects other origins, source addresses, hosts and unauthenticated requests. Connections from addresses outside `allowed_clients` are closed without a response. The controller console shows the reason and source address of rejected requests (rate-limited, without credentials or contents), which helps to find the correct proxy address. At most 16 connections are handled at once, each for at most 15 seconds. It does not trust forwarded IP headers. Confirm the observed proxy source address with the actual Docker configuration before deployment. Do not send Basic credentials across an untrusted upstream network.

### Example with nginx

This example uses the proxy `10.0.0.10`, a controller on node `10.0.0.20` with allocation `65004`, and the address `https://ark.example.com`.

`config/webui.json`:

```json
{
  "enabled": true,
  "bind": "0.0.0.0",
  "port": 65004,
  "origin": "https://ark.example.com",
  "allowed_clients": ["10.0.0.10"]
}
```

nginx:

```nginx
server {
    listen 443 ssl;
    server_name ark.example.com;
    ssl_certificate     /etc/letsencrypt/live/ark.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ark.example.com/privkey.pem;

    # Only your own network or VPN.
    allow 10.0.0.0/24;
    deny all;

    location / {
        proxy_pass http://10.0.0.20:65004;
        proxy_set_header Host $http_host;
    }
}
```

- With another HTTPS port, such as `listen 8443 ssl`, include it in `origin`: `https://ark.example.com:8443`. Do not use that port as a Pterodactyl allocation on the same address.
- If nginx runs on the node itself, the controller may see the node address or the Docker gateway, often `172.18.0.1`. The console shows the address it rejects.
- Changes to `config/webui.json` need a controller restart. Run `update prepare` first to keep the maps running.

| Result | Cause |
| --- | --- |
| 502 Bad Gateway | The dashboard did not start, or the proxy address is not in `allowed_clients`. Look for `Web console not started` or `Web request rejected` in the console, or run `check`. |
| 403 Forbidden | The address in the browser differs from `origin`, or nginx does not pass the Host header. |
| Repeated login prompt | Wrong password; copy it again from `secrets/webui.key`. |
| Buttons stay disabled | `enabled`, `health.enabled` or `players.enabled` is `false`, or a map state is unknown. |

**Restart** works like Stop and then starts the same maps again. **Restart running** skips maps that are offline; the console command `restart all` also starts those. If a map does not come back, the dashboard says so and it shows "Should be online".

Stop and Restart require a one-use challenge valid for 60 seconds and a typed confirmation: `STOP` or `RESTART` for one map, `STOP ALL` or `RESTART ALL` for all. The dialog names the selected maps.

Under **When** you choose what happens with players:

| Choice | Result |
| --- | --- |
| Now, only if nobody is online | Refused when a player is online or the count is unknown |
| Warn players, then after 1 to 60 min | A message in the game now and again shortly before (by default 5 minutes, 1 minute and 10 seconds). Then it continues, also when players are still online |
| Now, also with players online (Force) | Skips only the player check |

During a countdown the page shows the remaining time with **Cancel countdown**; other actions are blocked. After cancelling, players are told that the maintenance is cancelled. Maps that are offline are skipped. If a warning cannot be delivered or a map changes in the meantime, nothing is stopped. A countdown is not remembered: when the controller stops, it is gone. It is the same countdown as `restart all force in 5m` in the console; see [Maintenance](MAINTENANCE.md#announced-forced-manual-maintenance).

**Force** skips only the player check. Use it when nobody is really playing but the game still lists a player, or when the player count is unknown. Players who are online are disconnected without a warning; send a message first if needed. Saving is still required: if a save fails, nothing is stopped. The history shows it as a forced stop.

 A successful operation can mean that an asynchronous power command was accepted; the map status is independently monitored. The normal Pterodactyl console and scheduler remain available.

**Deployment caution:** restarting or stopping the controller using the standard Pterodactyl shutdown command may stop the game maps too. Plan a maintenance window, preserve existing configuration and keys, and test with isolated maps before deploying to production. Do not expose this experimental interface to the public internet.
