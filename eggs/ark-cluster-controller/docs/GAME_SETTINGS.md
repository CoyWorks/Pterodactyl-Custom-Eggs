# Game settings

The **Settings** page of the [dashboard](WEB_UI.md) puts the game settings of your maps next to each other. It only reads: nothing can be changed here yet.

## Turn it on

Reading is off by default and is turned on per map.

1. In the panel, open the map as administrator or owner, go to **Users** and edit the API account of the controller. Under **File**, allow **Read** and **Read content** (`file.read` and `file.read-content`). Nothing else is needed.
2. In the controller console:

   ```text
   map edit island game_settings=read
   check
   ```

3. Open **Settings** in the dashboard, or type `settings`.

To stop reading, use `map edit island game_settings=off` and remove the permissions.

**What this permission means:** `GameUserSettings.ini` normally contains the admin password of the game. The panel cannot limit the permission to one file, so someone who steals the API key can then read every file of that map. Keep the key private and use a separate account, as described in [Installation](INSTALLATION.md#dedicated-client-api-account).

## What you see

| View | Contents |
| --- | --- |
| Differences between maps | Settings that do not have the same effect on every map |
| Changed from the default | Settings that differ from ARK's default on at least one map |
| All settings | The whole catalog, also settings that are not in your files |

- A setting that is not in the file is shown with ARK's default. `1`, `1.0` and `1.000000` count as equal.
- "Start command" means that the setting is also in the start command of the map; that value is shown instead of the one in the file. When the panel hides part of the start command, such a setting can be missed.
- Point at a name to see the file, section and exact name.
- Lists, such as engram overrides, show the number of lines and are compared completely.

The page also warns about a setting that occurs twice with different values, a value that does not fit, and a setting in the wrong file or section. ARK probably ignores that last one.

In the console, `settings` shows the differences between the maps and `settings MAP` shows what that map changes from the defaults.

## Good to know

- The controller reads only `GameUserSettings.ini` and `Game.ini` in `ShooterGame/Saved/Config/LinuxServer`, and only when you open the page or use the command. The result is kept in memory for five minutes. Every read is visible in the activity log of the map in the panel.
- Passwords and web addresses are removed while reading. In sections of mods you see on/off and numbers; text is hidden, because it can contain a secret. Of hidden values you only see whether they are set, so two different passwords are not reported as a difference.
- The values come from the files. A change in a file works after the map restarts, and ARK can overwrite `GameUserSettings.ini` when it stops. Therefore change the file while the map is offline.
- Names and defaults come from the [ARK wiki](https://ark.wiki.gg/wiki/Server_configuration_(Survival_Evolved)), December 2026. They are not verified against the game itself. Settings that only exist in ARK: Survival Ascended are left out; if one is in your file, you see it under "Not in the catalog".
