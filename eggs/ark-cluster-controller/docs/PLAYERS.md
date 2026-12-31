# Players

Open **Players** in the dashboard. This page keeps one list of allowed players for all maps, and shows where players have their survivors.

## One list for all maps

ARK reads a file on every map: `ShooterGame/Binaries/Linux/PlayersExclusiveJoinList.txt`, with one ID per line. The controller keeps the main list with a name and a note, and writes only the IDs to the maps.

## Start using it

1. Allow changing files per map, if you have not done that for [game settings](GAME_SETTINGS.md#change-settings): the permissions **File > Read**, **Read content** and **Create**, and `map edit island game_settings=write`.
2. Add yourself with **Add player**, or use **Who is online?** while you are in the game. A Steam ID has 17 digits, an Epic ID 19. A player sees the own ID with `whoami` in the game console.
3. Select **Keep in sync** for a map. Players that are already in its file are added to the main list first.
4. Select **Only listed players** for that map. From the next start only players on the list can join.

**Test step 4 on one map first, with an account that is not on the list.** This uses `UseExclusiveList=True` in `GameUserSettings.ini`. The [ARK wiki](https://ark.wiki.gg/wiki/Server_configuration_(Survival_Evolved)) names that setting, but other guides say that the list only works with `-exclusivejoin` in the start command. If everybody can still join, add `-exclusivejoin` to the start command in the panel; the page then shows "on (start command)".

## Good to know

- **A change works after the map starts again.** That also applies to removing a player. A map that is offline gets the new list right away; a running map at the next start or restart by the controller, not when you start it directly in the panel.
- **One direction.** The main list goes to the maps. Otherwise an old file on one map could bring back a player you removed.
- **Changed by hand?** The page shows the difference and nothing is overwritten. **Add to list** takes the extra players into the main list; **Overwrite file** replaces the file. Both make the map equal to the main list again.
- **Protection against locking everybody out:** an empty list is never written, the last player cannot be removed while a map is in sync, and **Only listed players** is refused for a map without a list. The controller cannot know whether you are on the list yourself.
- The previous file is kept next to it as `PlayersExclusiveJoinList.txt.before-controller`. If the list cannot be written, the map still starts with its old list, and you get a message.
- **Stop sync** leaves the file on the map as it is.
- Names, notes and IDs are personal data. They are in `config/player-list.json` and not in events, history or Discord. **Who is online?** asks the maps at that moment and stores nothing. The console command `whitelist` prints the list in the console of the panel.

## Survivors and visits

**Where are the survivors?** looks at the names of the save files on every map and shows who has a survivor where. It needs **File > Read** and reads no contents. ARK writes the file when it saves, so a new survivor can take a while to appear.

Somebody with a survivor on more than one map probably joined a map directly instead of travelling through an obelisk. When they travel later, the incoming survivor normally replaces the one that is already there.

Two options, both off by default. They need `players.enabled` and health monitoring:

- **Remember who played where** stores the name, ID, last visit and total time per map, for 90 days. The times are estimates from a count about once a minute. Turning it off deletes everything that was remembered.
- **Tell a player in the game** sends a private message when somebody joins a map where they have no survivor, while they do have one on another map: "You already have a survivor on Ragnarok…". At most once a day per map. The message arrives after joining, so it cannot prevent anything.

Tell your players when you turn on remembering. This is personal data; it stays in `data/controller.sqlite3` and is not sent anywhere.

## Console

```text
whitelist
whitelist add 76561198000000000 Name
whitelist remove 76561198000000000
whitelist sync island on
whitelist resolve island add
whitelist resolve island overwrite
```
