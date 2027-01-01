# Quick start

> This guide is for 0.6.0 and newer. In 0.5.0 the same files are directly in the server root, without `config/` and `secrets/`; see the [0.5.0 guide](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/blob/ark-cluster-controller-v0.5.0/eggs/ark-cluster-controller/docs/QUICKSTART.md).

From nothing to a controlled cluster in about 15 minutes. The controller starts read-only and touches no map until you activate it in step 5.

**You need:** a working Pterodactyl panel with HTTPS, one or more ARK: Survival Evolved servers with RCON enabled, and a node that can reach GitHub and your panel.

## 1. Install the egg

1. Download `egg-ark-cluster-controller.json` from the newest **ARK Cluster Controller** [release](https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/releases).
2. In the panel: **Admin → Nests → Import Egg**.
3. Create a server with this egg: 128 MiB memory, 25% CPU, 256 MiB disk and one unused port. The port is only used by the optional dashboard; do not forward it to the internet.
4. Turn off **Start Server when Installed**.

## 2. Create an account for the controller

1. **Admin → Users → Create New**: a normal user, not an administrator.
2. For every map: **Users → New User**, enter its email address and select only **Control → Start** and **Control → Stop**. Add **File → Read** if you want [save file verification](SAVE_VERIFICATION.md).
3. Sign in as this user and create a key under **Account → API Credentials**. Copy it; the panel shows it only once.

## 3. Configure

Choose one route. Never paste keys into the controller console: the panel keeps its output.

### With SSH access to the node (recommended)

Start the controller, then run this on the node. `CONTROLLER_UUID` is the full server ID under **Settings → Debug Information**.

```sh
docker exec -it CONTROLLER_UUID python3 ark_setup.py
```

It asks for the panel address and API key, lists your servers, and asks for the RCON details of each map. Typed keys stay invisible. Every answer is tested where possible, nothing is saved until the end, and you can run it again later. Restart the controller afterwards.

### Without SSH

1. Under **Files**, open `config/controller.json`. Set `panel_url`, and give every map its name, `id` (the first eight characters of its server ID), `rcon_host` (a private address) and `rcon_port`. Remove the example maps and correct `groups`, or remove it.
2. Start the controller and type `setup`. It creates an empty file for every key you need.
3. Under **Files**, open each file it lists, paste the value and save.

| File | Contents |
| --- | --- |
| `secrets/api.key` | The API key from step 2 |
| `secrets/rcon.MAP.key` | The RCON (server admin) password of that map |
| `secrets/discord.NAME.key` | A Discord webhook URL, only with [Discord](DISCORD.md) enabled |
| `secrets/discord-bot.key` | The token of your Discord bot, only with the [Discord bot](DISCORD_BOT.md) |
| `secrets/webui.key` | Created automatically for the [dashboard](WEB_UI.md) |

## 4. Check

Type `check` in the controller console. It tests panel access, permissions, RCON and key files, and changes nothing. RCON is tested only on running maps, so start your maps first.

Fix every line marked `FAIL` and run it again until you see `CHECK PASSED`.

## 5. Activate

1. Decide whether the controller may start maps by itself. With `"autostart": true` it starts offline maps when the controller starts, except maps you stopped earlier. Set it to `false` for manual control.
2. Set `"enabled": true` in `config/controller.json` and type `config reload`.
3. Try it on one map without players: `save MAP`, then `stop MAP`, then `start MAP`.

**Remember:** from now on, stopping or restarting the controller also saves and stops your maps. Type `update prepare` first if you want them to keep running.

## Next steps

- [Dashboard in your browser](WEB_UI.md)
- [Scheduled restarts and player protection](MAINTENANCE.md)
- [Discord notifications](DISCORD.md)
- [Updating the controller](INSTALLATION.md#updating)
- [All commands](COMMANDS.md) and [troubleshooting](TROUBLESHOOTING.md)
