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

Up to 0.5.0 all program files were in the server root. Since 0.6.0 only the start files `controller.py` and `ark_setup.py` are there and the rest is in `app`. The installer moves the old files to the backup folder. Your configuration, keys and data stay in the server root. To go back, install v0.5.0 in the normal way; the unused `app` folder does no harm.
