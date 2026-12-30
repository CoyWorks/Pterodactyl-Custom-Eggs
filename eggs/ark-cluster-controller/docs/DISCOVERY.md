# Discovery and cluster check

The controller compares the servers in the panel with your maps at every start and then every 15 minutes. It only reads. It never adds, starts, stops or changes a server by itself. Set `"discovery": false` in `config/controller.json` to turn off the automatic comparison.

## New servers

A new ARK server that the API account can see is reported once: in the console, on the dashboard and as the event `map_discovered`. Give the account access to the server first; see [Installation](INSTALLATION.md#dedicated-client-api-account).

```text
discover
discover import a1b2c3d4 center
```

`discover` lists every visible server and its state. `discover import ID NAME` adds one server to the configuration, **disabled**. It fills in the RCON and query address when the panel shows them. Then:

1. Add missing addresses with `map edit`; the console shows the exact command.
2. Run `map enable NAME` and `setup`, and fill in the RCON password under **Files**.
3. Run `check`.

A server is recognized by `ShooterGameServer` in its start command. With another start script it is listed as "not recognized as ARK"; use `map add NAME ID` if you are sure. ARK: Survival Ascended is not supported.

A configured map that is missing from two complete answers of the panel is reported as `map_missing`. A failed request never marks a map as missing.

## Problems between maps

`check` also compares the maps with each other. The same results are on the Status page. New problems with the level FAIL are sent as `cluster_problem`, and `cluster_recovered` when they are solved.

| Checked | Level |
| --- | --- |
| Maps do not have the same cluster ID | FAIL |
| Two maps use the same RCON or query address | FAIL |
| Overlapping game and query ports; ARK also uses the game port + 1 | FAIL |
| No cluster ID or shared transfer folder, or different transfer folders | WARN |
| Configured RCON or query port differs from the start command | WARN |
| The save file to verify belongs to another map | WARN |
| Server is suspended, being installed or being moved | WARN |

`check` alone also reports a running map whose world file is more than two hours old, and whether the backup bridge and its watchers respond.

`SKIP` means that something could not be checked. It is not an approval:

- Cluster settings are hidden unless the API account has **Startup → Read** on the maps. That permission also lets the account read passwords in the start command. The controller only keeps the facts it needs and never stores or shows the command. Grant it only if you accept that a leaked API key would expose those passwords.
- The panel does not show whether a transfer folder is the same storage for every map. Test travel with an item of little value.
