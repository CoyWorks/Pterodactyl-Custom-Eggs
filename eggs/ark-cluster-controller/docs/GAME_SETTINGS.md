# Game settings

The **Settings** page of the [dashboard](WEB_UI.md) puts the game settings of your maps next to each other. You can also change settings there, if you allow that per map.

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

## Change settings

Changing is a separate choice per map. The API account also needs **File → Create** (`file.create`), which is what the panel requires for writing a file. Then:

```text
map edit island game_settings=write
check
```

**What this permission means:** the panel cannot limit it to these two files. Someone who steals the API key can then overwrite every file of that map, including saves. Make sure you have backups outside the panel's file manager, and use `write` only on maps where you want it.

In the dashboard, select the name of a setting. Choose the value and the maps, and select **Preview**. You see the exact line before and after, per map. **Save change** is available only after a preview. Waiting changes stay visible on the page; finished ones, with **Undo**, are under **Recent changes**. In the console:

```text
settings set island TamingSpeedMultiplier 5
settings set all TamingSpeedMultiplier default
settings changes
settings cancel 12
```

`default` removes the line, so that ARK uses its own default. In the console the change is made without a separate confirmation.

**When it happens.** ARK overwrites `GameUserSettings.ini` when it stops, so the file is only written while the map is offline. For an offline map that is immediately. For a running map the change waits until this controller starts or restarts the map, also by schedule. A start directly in the panel does not include waiting changes. No map is restarted for a change.

**What the controller does for every write:**

1. Copy the original to `GameUserSettings.ini.before-controller` or `Game.ini.before-controller` in the same folder, and check that copy. It contains the same passwords as the original and is replaced at the next change.
2. Check again that the map is offline and that nobody else changed the file.
3. Write the file and read it back. Only the selected line differs; comments, order and text format stay the same.
4. If the result is not right, put the original back.

If the original cannot be confirmed either, the map is **not started**, because ARK could replace a damaged file with defaults. The console says `NOT STARTED` and which file to check. The next start tries to repair it. If you repaired the file yourself, type `settings accept MAP`.

**Settings of mods, stats and other settings outside the catalog** can be changed when the line is already in the file and holds True, False or a number. Adding a new line stays a job for the file itself, for example when you install a mod: the controller cannot know which names a mod accepts. Removing a line does too, because the default is unknown. In the console, use the name as it is in the file; if it occurs in more than one section, the console shows what to type.

**What cannot be changed here:** passwords, web addresses, the list of mods (see [Mods](MODS.md#change-mods)), RCON, ports, lists such as loot and engram overrides, and text of mods. A setting in the start command is refused too, because the start command overrides the file; change it under **Startup** in the panel. The controller checks the type of a value, not whether it is sensible for your game.

## Profiles

A profile is a named set of settings, such as `Standard` or `Event weekend`. Select **Profiles** on the Settings page.

- **New profile** takes the current values of one map. You choose which settings go in. Settings that another map or profile uses, but this map does not, are stored as ARK's default.
- The list shows per map how many settings differ from the profile.
- **Apply** shows a preview per map first. After that it works like any other change: a map that is offline is changed right away, a running map at the next start or restart by the controller. **Undo** under **Recent changes** puts the replaced values of one map back together.
- To change a profile, change a map and save the profile again with the same name. Saving or deleting a profile never changes a map.

**A profile only changes the settings it contains.** Going back from `Event weekend` to `Standard` works when `Standard` contains every setting that the event changed. If you add a setting to the event later, save `Standard` again while the normal values are active.

Not part of a profile: server name and welcome message, because they belong to one map, and everything that [cannot be changed here](#change-settings). A mod setting is skipped on a map that does not have it in its file. A setting in the start command is skipped too.

In the console:

```text
profiles
profiles save island Standard
profiles apply all Standard
profiles show Standard
profiles delete Standard
```

`profiles save` takes all suitable settings; choosing is possible in the dashboard. `profiles apply` shows the changes and saves them without a separate confirmation. The profiles are in `config/settings-profiles.json`, without passwords. If you edit that file by hand and make a mistake, the controller says so and does not overwrite it.

## Good to know

- The controller reads only `GameUserSettings.ini` and `Game.ini` in `ShooterGame/Saved/Config/LinuxServer`, and only when you open the page, use the command or change a setting. The result is kept in memory for five minutes. Every read is visible in the activity log of the map in the panel.
- Passwords and web addresses are removed while reading. In sections of mods you see on/off, numbers and ARK's own lists; text is hidden, because it can contain a secret. Of hidden values you only see whether they are set, so two different passwords are not reported as a difference.
- The values come from the files and work after the map restarts. If you edit a file yourself, do that while the map is offline.
- Names and defaults come from the [ARK wiki](https://ark.wiki.gg/wiki/Server_configuration_(Survival_Evolved)), December 2026. They are not verified against the game itself. Settings that only exist in ARK: Survival Ascended are left out; if one is in your file, you see it under "Not in the catalog".
