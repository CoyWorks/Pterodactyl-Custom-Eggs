# Backups

The controller can use the backups of Pterodactyl itself. Nothing has to be installed on the node. Open **Backups** in the dashboard.

A backup contains the world folder of one map: the world, survivors and tribes. **It does not contain** game settings, mods, other server files or the shared CrossARK folder. ARK's own dated copies are left out as well.

## Turn it on

1. In the **admin area** of the panel, open each map under **Servers > Build Configuration** and set a **Backup limit**, for example 15. With a limit of 0 the panel refuses backups. This does not restart the server.
2. Give the API account on each map: **Backup > Create**, **Read** and **Download**. Also give **Delete** if the controller may lock backups or clean up old ones, and **Restore** if it may restore them.
3. Select **Turn on backups** on the page, or type `backup enable`. Then type `check`.

**Coming from the bridge?** The page then shows **Switch to Pterodactyl backups**. This also changes `save_verification` from `bridge` to `pterodactyl`, which needs **File > Read** on each map, and turns off `coordinated_restart`, because the panel cannot include the shared CrossARK folder. Backups of the bridge stay on the node.

**What these permissions mean:** somebody who steals the API key can download worlds with *Download*, remove unlocked backups with *Delete*, and replace or empty the files of the map with *Restore*. Give *Delete* and *Restore* only if you want to use them here; restoring in the panel works without them.

By default backups are stored on the node itself. **When the disk of the node fails, they are gone too.** The controller can keep a second copy somewhere else: see [Copies outside the node](OFFSITE_BACKUPS.md). Pterodactyl can also store its backups in S3 storage instead of on the node (`APP_BACKUP_DRIVER=s3`). The controller works with both.

## Make backups

- **Back up now**, **Back up all maps**, or `backup island` and `backup all`. A running map saves its world first and keeps running.
- On a schedule: a [schedule](MAINTENANCE.md#configure-schedules) with the action `backup`.
- Before every stop and restart: set `policy` in the `backup` section to `best-effort` or `required`. With `required` a map is not stopped when its backup fails.

The panel allows two backups per server per ten minutes by default. Keep that in mind with `policy`.

**Every backup is read back.** The controller downloads it, compares the checksum with the one of the panel, reads every file in it and looks for the world. The page shows how many survivors and tribes were found. This proves that the backup is complete and readable, not that ARK accepts the world. The controller must be able to reach the node on its public address for this. If that is not possible, set `"verify": false`.

## Clean up

Nothing is removed until you save a rule. A rule keeps the newest backups, the newest one of each day and the newest one of each week. Then:

- Old backups are removed only directly after a new one succeeded and was read back.
- Never removed: locked backups, backups from before a restore, backups you made in the panel, and the newest one that was read back.

Use a backup limit of at least the sum of the three numbers plus 3, so that there is always room for a new one and for a restore. `check` warns when the limit is too low.

## Restore a world

1. Stop the map. The controller refuses while it is not offline.
2. Select **Restore…** and type `RESTORE`.
3. The controller reads the backup back, makes a **safety backup** of the current world, restores the files and compares the size of the world with the backup.
4. Start the map yourself and look at the world. If it is not what you wanted, restore the backup marked **before a restore**.

If something fails before step 3 replaces files, nothing was changed. If it fails while files are replaced, the console says that the world can be incomplete: do not start the map, and restore again.

The server is never emptied first. Survivors and tribes that were created after the backup therefore keep their files. Files with the same name are replaced.

**CrossARK:** a restore moves one map back in time, not the others. A dino or survivor that travelled away after the backup exists twice; one that arrived after the backup is gone. Warn your players.

If the controller stops during a restore, the panel continues it. Wait until the panel no longer shows the server as restoring, and check the world yourself.

## Console

| Command | Result |
| --- | --- |
| `backup enable` / `backup disable` | Turn panel backups on or off |
| `backup status` | List the backups with their ID |
| `backup verify` | Read the newest backup of every map again |
| `backup all`, `backup island` | Make a backup |
| `backup retain 5 5 2` / `backup retain off` | Keep 5 newest, 5 daily and 2 weekly, or remove nothing |
| `backup restore island 1a2b3c4d` | Show what a restore would do; add `confirm` to do it |

## Settings

```json
"backup": {
  "enabled": true,
  "method": "panel",
  "policy": "off",
  "timeout_seconds": 600,
  "verify": true,
  "retain": {"last": 5, "daily": 5, "weekly": 2}
}
```

`timeout_seconds` is how long the controller waits for the panel; 900 at most. The other method, `bridge`, uses a service on the node and can include the CrossARK folder. See [Backup bridge](BACKUP.md).
