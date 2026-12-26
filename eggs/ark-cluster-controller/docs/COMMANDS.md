# Commands

Use the Pterodactyl console of the **controller**, not a managed game server. Replace an alias with one from controller.json.

| Command | Behavior |
| --- | --- |
| status | Read current Pterodactyl states for all maps. |
| status island | Read one map's state. |
| save all | Send each running server its configured save command. |
| save ragnarok | Send one server its save command. |
| start all | Start offline maps; skip already running/starting ones. |
| start island | Start only one map. |
| stop all | Preflight, save every selected running map, wait, then gracefully stop and confirm offline. |
| stop ragnarok | Save and stop only one map. |
| restart all | Run the complete stop workflow, then start all selected maps only if it succeeded. |
| restart island | Save, stop and start one map. |
| help | Show commands and configured aliases. |

## Pterodactyl power buttons

- **Start:** starts the controller; with autostart enabled and no guard marker, starts offline managed servers.
- **Stop:** sends the Egg's `shutdown` command, which runs the same pre-save/stop workflow and exits the controller.
- **Restart:** panel stops then starts the controller. With an enabled autostart setting this acts as a cluster restart; if shutdown was incomplete, the guard blocks automatic start. With autostart disabled, use `restart all` for cluster restart.
- **Kill:** avoid it. Forced termination of the controller does not coordinate shutdown of games.

The pre-stop save commands are issued through the Client API in parallel. A successful response is an acknowledgment only. The controller then waits the configured delay and issues graceful stop signals. If a target is already starting, it refuses the shutdown rather than assume a save was possible. If Pterodactyl forces the controller down before its workflow finishes, inspect the target states and guard before resuming.
