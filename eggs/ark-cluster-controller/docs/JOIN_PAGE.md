# Join page

One public page where players see the maps of your cluster and join one with a button. They only need to remember the address of the page. It is not a hub: every map keeps its own address, and the button opens Steam with that address.

The page shows the name, address, state and number of players of each map, plus a reminder to travel through an obelisk. It shows no player names, IDs, panel addresses or versions.

The [Discord bot](DISCORD_BOT.md) can show the same addresses with `/ark join`.

## Set it up

1. Give the controller a second allocation, for example port `65005`.
2. Create `config/join.json`:

```json
{
  "enabled": true,
  "bind": "0.0.0.0",
  "port": 65005,
  "allowed_clients": ["10.0.0.10"],
  "title": "Our ARK cluster",
  "maps": {
    "theisland": "203.0.113.10:27015",
    "ragnarok": "203.0.113.10:27017"
  }
}
```

3. Put a reverse proxy with HTTPS in front of it, and restart the controller. Use `update prepare` first to keep the maps running.

- `maps` uses the names from `controller.json`, in the order you want on the page. Type the public address of each map yourself; the controller does not guess it. Use the **query port**, not the game port. Try the button before you share the page.
- `allowed_clients` is the private address of the proxy, as for the [dashboard](WEB_UI.md).
- Health monitoring must be on. Without it every map shows "Status unknown". The player count also needs `players.enabled` and RCON.

nginx, with its own `server_name`:

```nginx
server {
    listen 443 ssl;
    server_name play.example.com;
    ssl_certificate     /etc/letsencrypt/live/play.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/play.example.com/privkey.pem;

    location / {
        proxy_pass http://10.0.0.20:65005;
    }
}
```

Never use the port of the dashboard here.

## Good to know

- The page has its own listener. It cannot reach the dashboard, takes no input and has no controls. It is built at most once every 15 seconds from what health monitoring already knows, so visitors cause no requests to the panel or the maps.
- It handles 16 connections at once. For a busy public page, add caching or rate limits in the proxy.
- Since 2023 some players report that Steam refuses these links for ARK. The page therefore also explains how to add a map to the Steam favorites.
- Players of the Epic version cannot use the Steam button. The address is on the page as text.
