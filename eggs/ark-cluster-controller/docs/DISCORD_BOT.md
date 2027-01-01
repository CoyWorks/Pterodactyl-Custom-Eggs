# Discord bot

Let members of your Discord server see and join the maps, and start, stop, restart or save them. You decide per action which roles may do it, and for which maps. Off by default.

This is separate from the [notifications](DISCORD.md), which use a webhook and only send messages.

| Command | What it does | Who |
| --- | --- | --- |
| `/ark status` | Shows which maps run and how many people play. Only the person who asks sees the answer. | Everyone in the Discord server |
| `/ark join` | Shows the address, state and mods of the maps, and how to join. Only the person who asks sees the answer. | Everyone in the Discord server |
| `/ark players` | Shows the names of the people who play now. Only the person who asks sees the answer. | Roles in the **See players** table, for their maps |
| `/ark start MAP` | Starts a map, and sends a message when it can be joined | Roles in the **Start** table |
| `/ark start MAP` | Posts a question with the buttons **Start** and **Not now** | Roles in the **Ask for a start** table |
| `/ark stop MAP` | Saves and stops a map | Roles in the **Stop** table |
| `/ark restart MAP` | Saves and restarts a map, and sends a message when it can be joined | Roles in the **Restart** table |
| `/ark save MAP` | Saves the world of a running map | Roles in the **Save** table |
| `/ark day MAP` | Makes it morning and tries to stop rain and fog, also while people play; see [Day, rain and fog](DAYTIME.md) | Roles in the **Make it day** table |

A question is open for 30 minutes. Only somebody from the **Start** table can agree, and the first answer counts. Questions are forgotten when the controller restarts.

To let maps stop by themselves when nobody plays, use [Sleep when empty](SLEEP.md). Together they work well: a player starts a map, and it stops again after everybody has left.

`/ark join` uses the addresses in `config/join.json`, the file of the [join page](JOIN_PAGE.md). You do not need the page itself for this; a file with only the addresses is enough:

```json
{
  "enabled": false,
  "maps": {
    "island": "203.0.113.10:27015",
    "ragnarok": "203.0.113.10:27017"
  }
}
```

Use the names from your own configuration and the public address with the **query port**. Changes work at once. When the page is on and has a `url`, the answer also gets a button that opens it.

## Set it up

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and choose **New Application**.
2. Under **Bot**, choose **Reset Token** and copy the token. Turn **Public Bot** off, so that only you can invite it. Discord may ask you to set the install link under **Installation** to **None** first. The bot needs none of the **Privileged Gateway Intents**.
3. Make the file `secrets/discord-bot.key` in the files of the controller, with only the token in it. Never share the token or put it in Discord; whoever has it can act as the bot.
4. Open **Discord** in the dashboard and choose **Turn on**.
5. Choose **Invite the bot** and add it to your Discord server. It asks for no permissions in the server.
6. Choose your Discord server on the page.
7. Add roles to the tables. A new table is empty, so nobody may do anything yet.

The commands appear in Discord within a minute. Restart Discord if you do not see them.

Administrators in Discord can also hide the commands in certain channels, under **Server Settings > Integrations**.

## What is safe to know

- **Whoever can give a role in Discord can give its rights.** Look at who has **Manage Roles** before you add a role to **Stop**. Being owner or administrator of the Discord server gives no rights here by itself.
- Nobody can stop or restart a map from Discord while somebody is playing, or when the number of players is unknown. There is no force, backup, restore or change of settings in Discord.
- The world is always saved before a stop or restart, and your backup policy applies.
- A start does what Start in the dashboard does. It is refused during maintenance or an update of the controller. **A map that you stopped yourself can be started again from Discord**; turn the bot off if that must not happen.
- `/ark players` shows names as the game gives them, never Steam IDs.
- The history in the dashboard shows who did something, as `name (Discord)`.
- The bot makes an outgoing connection to Discord. No port has to be opened. It can only see its own commands, not messages or members.
- When Discord does not work, the maps, the dashboard and schedules go on as usual.
- One person can use at most 10 commands per minute.

## Configuration

The dashboard writes this for you:

```json
"discord_bot": {
  "enabled": true,
  "guild": "123456789012345678",
  "roles": {
    "start": {"234567890123456789": "all"},
    "ask": {"345678901234567890": ["ragnarok"]},
    "stop": {"234567890123456789": ["island", "ragnarok"]},
    "restart": {"234567890123456789": "all"},
    "save": {"234567890123456789": "all"},
    "day": {"345678901234567890": "all"},
    "players": {"345678901234567890": "all"}
  }
}
```

`guild` is the ID of the Discord server. The ID of the role `@everyone` is the same number.

## Problems

Type `discord bot` in the console for the state and the tables, or `check`.

| Message | Cause |
| --- | --- |
| secrets/discord-bot.key is missing or does not contain a bot token | The file has another name, or contains something else, like the client secret |
| Discord does not accept the token | The token was reset; put the new one in the file |
| the bot may not add commands in that Discord server | The bot was removed, or invited without commands; use **Invite the bot** again |
| The application did not respond (in Discord) | The controller is off or has no connection |
