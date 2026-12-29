# Upgrading older versions

The normal procedure is described under [Updating](INSTALLATION.md#updating).

## Upgrade from 0.1.0

Back up the controller's existing source, configuration and key securely before upgrading. Keep `controller.json` and `api.key` on the existing instance; the old map entries are enabled by default. Import the updated Egg and follow your panel's supported reinstall/update procedure only during a maintenance window: stopping a live controller can stop managed maps. Alternatively a trusted administrator can replace `controller.py` while the controller is offline. Verify the roster with `map list` and `group list` in read-only mode first. No runtime roster edit requires reimporting the Egg.

## Upgrade to 0.3.0-dev

The updated installer preserves the current configuration and key files and installs all controller modules. When updating manually, copy the complete set listed under [Manual upgrade to 0.5.0](#manual-upgrade-to-050) together while the controller is offline. Back up these files and `scheduler-state.json` before upgrading. Existing configuration continues to work; new sections default off. Review [maintenance](MAINTENANCE.md), [backup](BACKUP.md) and [Discord](DISCORD.md) separately, then enable only tested features. Do not reinstall or stop an active live controller without checking the game shutdown behavior.

## Upgrade to 0.3.2-dev

The installer additionally installs `ark_save_verification.py`; copy all controller modules together for manual upgrades. Preserve the existing configuration and protected keys. Enable [SaveWorld verification](SAVE_VERIFICATION.md) individually after testing the chosen backend. If using the bridge, upgrade its script and adjacent integration module together before enabling the new metadata operation.

## Manual upgrade to 0.5.0

Use this only if the node cannot reach GitHub. Copy the files from the release bundle. For a manual upgrade, copy all eight modules together while the controller is offline:

- `controller.py`
- `ark_maintenance.py`
- `ark_integrations.py`
- `ark_save_verification.py`
- `ark_setup.py`
- `ark_updates.py`
- `ark_web.py`
- `ark_web_assets.py`

The last two provide the optional [web dashboard](WEB_UI.md). Without them the controller keeps running and reports that the web interface is unavailable. The other six are required.
