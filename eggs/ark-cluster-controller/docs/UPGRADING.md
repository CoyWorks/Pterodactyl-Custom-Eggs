# Manual upgrade

The normal procedure is under [Updating](INSTALLATION.md#updating). Use this page only if the node cannot reach GitHub.

Run `update prepare`, stop the controller and put `ark-cluster-controller.tar.gz` and `ark-cluster-controller.tar.gz.sha256` of the release in an empty folder on the node. Check the download, unpack it, and run its installer as root with the controller's server directory:

```sh
sha256sum -c ark-cluster-controller.tar.gz.sha256
tar -xzf ark-cluster-controller.tar.gz
sh install.sh /var/lib/pterodactyl/volumes/CONTROLLER_UUID
chown -R pterodactyl:pterodactyl /var/lib/pterodactyl/volumes/CONTROLLER_UUID
```

This does the same as a normal update: it keeps settings, keys and data, and saves the previous version in a `pre-install.*.bak` folder. The owner can differ per node; check it with `ls -ln` before the installation.

## Going back

An older version may refuse settings that it does not know, and cannot read a newer history (`data/controller.sqlite3`). Without that history it does not start maps by itself. Every update therefore keeps the program, `config/` and `data/` of that moment together in `pre-install.DATE.bak`. Keys are not copied; they stay in `secrets/`.

**Not while a restore is unfinished.** Older versions do not know the block on such a map and would start it. First finish the restore, or accept the world. `data/` must not contain a file `restore-unfinished.*`.

1. Install the old version in the normal way, with `update prepare` first. Do not start the controller yet.
2. Find the `pre-install.*.bak` folder from the day you updated **away from** that version.
3. Move the current `config` and `data` folders somewhere else, and copy `config` and `data` from that folder to the server root.
4. Start the controller and type `check`.

Settings and history from after that update are not in the old folders. The worlds of your maps are not touched.

Tested at every change: updating from 0.8.0 and from 0.10.0-rc.4, and going back to both in this way.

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
