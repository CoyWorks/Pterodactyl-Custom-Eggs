# Mods

Open **Mods** in the dashboard, or type `mods`. You see every Steam Workshop mod that your maps use, with its name, the date of the last update, and:

- **Not on Ragnarok:** the maps do not have the same mods. Dinos and items of a mod can be lost when they travel to a map without it.
- **Not the same order:** the order decides which mod wins when two change the same thing.
- **Updated after The Island started:** the map still runs the old version. Players who already have the new version may not be able to join until it restarts.
- **Not found on Steam:** the mod was removed or made private. A new installation of the map cannot download it any more, so keep a copy.

The controller reads the list from `ActiveMods` in `GameUserSettings.ini`, which needs `game_settings=read` for the map (see [Game settings](GAME_SETTINGS.md)), or from `GameModIds` in the start command, which then counts.

Many eggs put the mods in a variable under **Startup**, for example `?GameModIds=${MOD_ID}`. The controller can only read that with the permission **Startup > Read** on the map. That permission also shows it the other variables, including passwords; the controller does not use, store or show those.

Names and dates come from the public Steam Web API. The controller sends only the numbers of the mods there.

**Nothing is installed or changed.** Whether a restart also downloads the update depends on how your server installs mods, for example with `-automanagedmods`.

## Notice of updates

Turn on the option at the bottom of the page, or set `"mod_check": true` in the configuration. Every six hours the controller checks whether a mod was updated after a running map started. You get one message per update, in the activity and on Discord as `mod_updated`. No map is restarted for it.
