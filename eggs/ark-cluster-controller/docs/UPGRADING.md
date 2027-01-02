# Manual upgrade

The normal procedure is under [Updating](INSTALLATION.md#updating). Use this page only if the node cannot reach GitHub.

Run `update prepare`, stop the controller and extract `ark-cluster-controller.tar.gz` of the release into an empty folder on the node. Then run its installer as root with the controller's server directory:

```sh
sh install.sh /var/lib/pterodactyl/volumes/CONTROLLER_UUID
chown -R pterodactyl:pterodactyl /var/lib/pterodactyl/volumes/CONTROLLER_UUID
```

This does the same as a normal update: it keeps settings, keys and data, and saves the previous version in a `pre-install.*.bak` folder. The owner can differ per node; check it with `ls -ln` before the installation.

## Files

| Folder | Contents |
| --- | --- |
| server root | Start files `controller.py` and `ark_setup.py` |
| `app/` | The program; replaced at every installation, so do not store files here |
| `config/` | `controller.json`, `controller.json.previous`, `webui.json`, `join.json`, `settings-profiles.json`, `player-list.json` |
| `secrets/` | `api.key`, `rcon.ALIAS.key`, `discord.NAME.key`, `webui.key`, `webui-users.key`, `backup.key`, `offsite.key`, `discord-bot.key` |
| `data/` | History, schedule state and markers that the controller maintains |

`secrets/` is excluded from Pterodactyl backups. To save a copy of your setup, download `config/`, and store the keys somewhere safe.

## Very old versions

If `controller.json` is directly in the server root instead of in `config/`, install version `v0.8.0` first and start it once. It moves your files to the folders. Then update to the newest version.
