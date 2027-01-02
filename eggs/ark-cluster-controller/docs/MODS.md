# Mods

Open **Mods** in the dashboard, or type `mods`. You see every Steam Workshop mod that your maps use, with its name, the date of the last update, and:

- **Not on Ragnarok:** the maps do not have the same mods. Dinos and items of a mod can be lost when they travel to a map without it.
- **Not the same order:** the order decides which mod wins when two change the same thing.
- **Old version on The Island:** the mod was updated on Steam after it was installed there. Players who already have the new version may not be able to join until the map restarts.
- **Not installed yet on Ragnarok:** the mod is in the list, but its files are not on the map. It is downloaded at the next start, or the download failed.
- **Not found on Steam:** the mod was removed or made private. A new installation of the map cannot download it any more, so keep a copy.

The controller reads the list from `ActiveMods` in `GameUserSettings.ini`, which needs `game_settings=read` for the map as described in [Game settings](GAME_SETTINGS.md), or from `GameModIds` in the start command, which then counts.

Many eggs put the mods in a variable under **Startup**, for example `?GameModIds=${MOD_ID}`. The controller can only read that with the permission **Startup > Read** on the map. That permission also shows it the other variables, including passwords; the controller does not use, store or show those.

Names and dates come from the public Steam Web API. The controller sends only the numbers of the mods there.

Whether a restart also downloads an update depends on how your server installs mods, for example with `-automanagedmods`.

## Change mods

**Change mods** shows one list for all maps. Add a mod with its Workshop link or number, choose the maps per mod, and put them in order. When two mods change the same thing, ARK uses the one that is higher in the list.

**Preview** shows per map what is added, removed or moved. Nothing has changed until you save. After saving, each map uses the new list at its next start and downloads the mods itself. The page shows which maps still need a restart. Restart them from the dashboard, or at night with [Restart to update](GAME_UPDATES.md#update-at-night) for updates only.

**Removing a mod removes its buildings, items and dinos from the world**, also when you add the mod again later. With [panel backups](PANEL_BACKUPS.md) on, the controller makes a backup of the map first, and removes nothing when that fails. To get them back, undo the change *and* restore that backup.

- **Undo last change** puts back the previous list of one map, after a preview.
- **Does not have your saved list** means that somebody changed the mods in the panel. Use the saved list again, or change your list.
- **One map can fail while the others succeed.** The maps then have different mods, and players who travel with items or dinos of a missing mod can lose them. You get the event `mods_partly_changed`. Do not restart the maps that did get the new list; solve the reason in the console, then preview and save again.

### What it needs

- The mods of a map must be in a variable under **Startup**, as `?GameModIds=${NAME}` or `?GameModIds={{NAME}}` in the start command, and the variable must be editable for users. For mods in `GameUserSettings.ini`, change `ActiveMods` there by hand.
- `-automanagedmods` in the start command, or another way in which your server downloads mods.
- **Startup > Read** and **Startup > Update** for the API account. With these, somebody who gets hold of the API key can read and change all variables of the map, including passwords.

The list is stored as `mod_list` in `config/controller.json`. Changes are visible in the activity log of the panel.

## Notice of updates

Turn on the option at the bottom of the page, or set `"mod_check": true` in the configuration. Every three hours the controller checks whether a running map has an old version. You get one message per update, in the activity and on Discord as `mod_updated`. To restart for it at night, see [Game updates](GAME_UPDATES.md#update-at-night).
