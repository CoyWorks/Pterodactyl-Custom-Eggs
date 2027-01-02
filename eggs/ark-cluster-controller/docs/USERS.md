# Dashboard users

Give other people their own login for the [dashboard](WEB_UI.md), with only the rights they need. Open **Status** and go to **Dashboard users**.

| Role | May |
| --- | --- |
| Look | See maps, number of players, activity and history |
| Operate | Also start, stop, restart and save maps, make it day, and send messages to players |
| Everything | All pages, including settings, mods, backups, restoring, schedules and users |

For Look and Operate you choose the maps. Other maps and their history are not shown.

An operator can stop or restart a map only when nobody is online. **Force** and a countdown disconnect players, so they stay with administrators, and so do backups, also through the API. An operator can cancel a countdown for their own maps.

## Passwords

The controller makes the password and shows it once. Send it in a safe way; the person can keep it in a password manager. Nobody can choose a password, and a forgotten one is replaced with **New password**.

- A removed user, a new password and changed rights work at the next click. An action that already runs is finished.
- To sign in as somebody else, close the browser completely or use a private window. The browser remembers the login until then.
- `admin` always exists; its password is in `secrets/webui.key` and is not managed here. Use that account only yourself.

The history shows who did something, such as "by anna". A refused request is recorded as well.

Users are stored in `secrets/webui-users.key`, without readable passwords. If that file is damaged, only `admin` can sign in until you correct or delete it and restart the controller.

The rights apply to this dashboard. They change nothing for accounts in Pterodactyl, and everybody who can use the console of the controller can do everything.
