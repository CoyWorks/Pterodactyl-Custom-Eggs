# Direct RCON saves (ARK: Survival Evolved)

A panel command acknowledgment does not prove that the interactive RCON process forwarded the command into the game. A real installation reported broken-pipe errors for both maps even though the controller reported success. A fresh RCON request returned World Saved on both maps and their current worldfiles changed.

The controller now sends every SaveWorld over its own fresh Source RCON TCP connection (including authentication), waits for the matching response packet containing World Saved, and closes the socket. An empty, unexpected, missing or rejected reply counts as failure. It does not retry or fall back to the Pterodactyl console. If any selected running map fails the save phase, no new stop signal is issued to any selected map; restart is aborted. SaveWorld still does not independently verify the save file or disk durability.

## Configure

For each enabled map, configure rcon_host and rcon_port in controller.json. Use the actual internal query destination for the map's **RCON TCP** port, not its UDP game/query port. Provision one protected secret file beside controller.py, named rcon.ALIAS.key, containing the corresponding ARK server admin/RCON password as a single line. Never include a password in the config, startup command, issue, console, or source repository.

- RCON uses plaintext network transport. Only RFC1918 private IPv4, IPv6 ULA, and loopback addresses are allowed; all resolved addresses must be private. Use an isolated trusted network or VPN; do not expose RCON to the internet.
- Use numeric private addresses if possible. DNS resolution can exceed the configured timeout; the first resolved private address is used.
- rcon_timeout_seconds defaults to 60 and accepts 1–180 seconds for connection, auth and response together.
- SaveWorld is the only supported save command in this ARK SE release. Existing configurations without endpoints or a corresponding secret cannot save/stop/restart running maps until configured. Start and status remain available.
- On the controller container filesystem, restrict secret permissions to 0600 and ownership to the container user. The installer adds `secrets/` to `.pteroignore`; review host/third-party backup exclusions separately.
- Only fixed commands are sent: SaveWorld, ListPlayers and Broadcast. Broadcast accepts operator text after validation as a single line of at most 200 plain characters.
- The Pterodactyl service account still needs start, stop and status access. The controller does not use a panel-console command for saves, although existing console permissions may still exist.

Test a manual save on a disposable map, verify the reply and actual current worldfile timestamp, and only then test stop/restart in a maintenance window.

**Upgrading while maps are live:** stopping/restarting the old controller normally triggers cluster shutdown. Back up the existing controller and configure new credentials first, and perform a controlled upgrade when the games are already safely offline. Do not select restart in the panel just to load the new source while players are present.

Reference: https://developer.valvesoftware.com/wiki/Source_RCON_Protocol

For additional evidence of a completed world save, enable [world-file verification](SAVE_VERIFICATION.md) per map. RCON confirmation remains mandatory.
