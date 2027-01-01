# Upgrading older versions

The normal procedure is described under [Updating](INSTALLATION.md#updating).

## Upgrade from 0.1.0

Back up the controller's existing source, configuration and key securely before upgrading. Keep `controller.json` and `api.key` on the existing instance; the old map entries are enabled by default. Import the updated Egg and follow your panel's supported reinstall/update procedure only during a maintenance window: stopping a live controller can stop managed maps. Alternatively a trusted administrator can replace `controller.py` while the controller is offline. Verify the roster with `map list` and `group list` in read-only mode first. No runtime roster edit requires reimporting the Egg.

## Upgrade to 0.3.0-dev

The updated installer preserves the current configuration and key files and installs all controller modules. When updating manually, follow [Manual upgrade](#manual-upgrade) while the controller is offline. Back up these files and `scheduler-state.json` before upgrading. Existing configuration continues to work; new sections default off. Review [maintenance](MAINTENANCE.md), [backup](BACKUP.md) and [Discord](DISCORD.md) separately, then enable only tested features. Do not reinstall or stop an active live controller without checking the game shutdown behavior.

## Upgrade to 0.3.2-dev

The installer additionally installs `ark_save_verification.py`; copy all controller modules together for manual upgrades. Preserve the existing configuration and protected keys. Enable [SaveWorld verification](SAVE_VERIFICATION.md) individually after testing the chosen backend. If using the bridge, upgrade its script and adjacent integration module together before enabling the new metadata operation.

## Manual upgrade

Use this only if the node cannot reach GitHub. Run `update prepare`, stop the controller and extract `ark-cluster-controller.tar.gz` of the release into an empty folder on the node. Then run its installer as root with the controller's server directory:

```sh
sh install.sh /var/lib/pterodactyl/volumes/CONTROLLER_UUID
chown -R pterodactyl:pterodactyl /var/lib/pterodactyl/volumes/CONTROLLER_UUID
```

This does the same as a normal update: it keeps configuration, keys and data, and saves the previous version in a `pre-install.*.bak` folder. The owner can differ per node; check it with `ls -ln` before the installation.

## Layout change in 0.6.0

Up to 0.5.0 all files were in the server root. Since 0.6.0:

| Folder | Contents |
| --- | --- |
| server root | Start files `controller.py` and `ark_setup.py` |
| `app/` | The program; replaced at every installation, so do not store files here |
| `config/` | `controller.json`, `controller.json.previous`, `webui.json` |
| `secrets/` | `api.key`, `rcon.ALIAS.key`, `discord.NAME.key`, `webui.key`, `webui-users.key`, `backup.key`, `offsite.key`, `discord-bot.key` |
| `data/` | Operation journal, schedule history and markers that the controller maintains |

The normal [update](INSTALLATION.md#updating) is enough. At its first start the new version moves your files; you see one line about it in the console. Files are renamed and not copied, so no old copy of a key stays behind. An interrupted move continues at the next start. `secrets/` is excluded from Pterodactyl backups.

If you see `FILE LOCATION ERROR`, two different versions of a file exist, or a file is a symbolic link. Nothing has been moved and no map was touched. Keep the right file in the folder, delete the one in the server root and start again.

## Going back to 0.5.0

1. Type `update prepare rollback` instead of `update prepare`, and wait for `UPDATE PREPARED`. In read-only mode there is nothing to prepare, but the command is still needed.
2. Within 10 minutes, **Stop** the controller. It reports `ROLLBACK READY`: your files are back in the server root and the maps keep running.
3. Set **Controller version** to `v0.5.0`, click **Reinstall Server** and start the controller.

If the new version cannot start, move the files by hand under **Files**: everything from `config/`, `secrets/` and `data/` to the server root. Include the hidden files in `data/`.

If you installed 0.5.0 without this step, it shows an example configuration in read-only mode; no map is touched. Stop it, delete the example `controller.json` and `scheduler-state.json` from the server root, move your files back and start again. Installing the newer version again also works: it finds your files in the folders.
