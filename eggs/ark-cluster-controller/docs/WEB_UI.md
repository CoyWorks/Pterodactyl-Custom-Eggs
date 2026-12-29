# Private web dashboard (experimental)

The optional dashboard runs inside the existing controller process. It exposes Start, Save and Stop for enabled maps and the cluster, and can show a message to players on running maps. It shares the same controller locks, player gates and verified pre-stop saves. A message is limited to one validated line for the game's `Broadcast` command. No other console or RCON commands, force controls, or configuration editing are exposed. Activity is a bounded in-memory feed of translated controller events, not a raw console log or persistent audit trail.

## Local test

Use an isolated test controller first. Web access is disabled unless `webui.json` is created and the controller process starts again. Enable health monitoring in `controller.json`: unknown or stale map state disables the relevant controls. Set `players.enabled` to `true` as well: the dashboard refuses Stop while player awareness is disabled, because it cannot check for connected players.

```json
{"enabled": true, "bind": "127.0.0.1", "port": 65004, "origin": "http://127.0.0.1:65004", "allowed_clients": ["127.0.0.1"]}
```

Create `webui.key` next to `controller.json` as the controller account (`umask 077; openssl rand -hex 32 > webui.key`). Use HTTP Basic username `admin` and the generated password. Keep the key out of Git and panel backup exports. The listener accepts HTTP only on loopback; a browser outside this container cannot directly reach that listener.

## LAN access

Use a private HTTPS reverse proxy with an appropriate Pterodactyl allocation, exact private proxy source IP in `allowed_clients`, `bind` matching the container listener (typically `0.0.0.0`), and the exact HTTPS browser origin. Preserve the browser Host header, never expose the upstream plaintext port publicly, and firewall access to trusted LAN/VPN clients. The application rejects other origins, source addresses, hosts and unauthenticated requests. Connections from addresses outside `allowed_clients` are closed without a response. The controller console shows the reason and source address of rejected requests (rate-limited, without credentials or contents), which helps to find the correct proxy address. At most 16 connections are handled at once, each for at most 15 seconds. It does not trust forwarded IP headers. Confirm the observed proxy source address with the actual Docker configuration before deployment. Do not send Basic credentials across an untrusted upstream network.

Stop requires a one-use challenge valid for 60 seconds and a typed confirmation naming the selection. A successful operation can mean that an asynchronous power command was accepted; the map status is independently monitored. The normal Pterodactyl console and scheduler remain available.

**Deployment caution:** restarting or stopping the controller using the standard Pterodactyl shutdown command may stop the game maps too. Plan a maintenance window, preserve existing configuration and keys, and test with isolated maps before deploying to production. Do not expose this experimental interface to the public internet.
