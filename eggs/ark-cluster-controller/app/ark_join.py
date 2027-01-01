# SPDX-License-Identifier: GPL-3.0-only
"""Public page that lists the maps and lets a player join one.

Separate from the dashboard on purpose: its own port, no input, no session and no controls.
It only shows what the operator typed in config/join.json plus the state and player count.
Requests never reach the panel or a map: the page is built from what health monitoring knows.
"""
import html
import ipaddress
import http.server
import json
import re
import threading

from ark_activity import title
from ark_paths import locate
from ark_web import BoundedServer, RejectionLog, listener

CACHE_SECONDS = 15
SCRIPT = """document.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-address]");
  if (!button) return;
  try {
    await navigator.clipboard.writeText(button.dataset.address);
    button.textContent = "Copied";
  } catch {
    getSelection().selectAllChildren(button.closest("article").querySelector("code"));
    button.textContent = "Press Ctrl+C";
  }
  setTimeout(() => (button.textContent = "Copy address"), 2500);
});
"""
STATES = {"ready": "Online", "running-unverified": "Online", "starting": "Starting", "stopping": "Offline",
          "offline": "Offline", "offline-unclassified": "Offline", "unexpected-offline": "Offline"}
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
STYLE = """*{box-sizing:border-box}
body{margin:0;background:#11161d;color:#eef3f8;font:16px/1.5 system-ui,sans-serif}
main{max-width:680px;margin:auto;padding:32px 20px}
h1{margin:0 0 20px;font-size:28px}
h2{margin:0;font-size:19px}
p{margin:0}
article{display:flex;gap:16px;align-items:center;justify-content:space-between;background:#1a222d;border:1px solid #303b49;border-radius:12px;padding:16px 20px;margin-bottom:12px}
.state{color:#a2afbf}
.online{color:#70e1ae}
code{color:#a2afbf;font-size:14px;overflow-wrap:anywhere}
a,button{display:inline-block;background:#1c6b50;color:#fff;font:600 16px/1.5 system-ui,sans-serif;text-decoration:none;border:0;border-radius:8px;padding:10px 20px;cursor:pointer}
a:hover,a:focus-visible,button:hover,button:focus-visible{background:#237f60}
button{background:#303b49}
button:hover,button:focus-visible{background:#3d4a5b}
.do{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}
ol{margin:0 0 12px;padding-left:22px}
section{margin-top:28px}
section h2{margin-bottom:8px}
.tip{color:#a2afbf;margin-top:20px}
"""


def public_maps(maps):
    """{map: public address}, as typed in config/join.json."""
    if not isinstance(maps, dict) or not maps or len(maps) > 32:
        raise ValueError("maps must contain the public address of 1 to 32 maps")
    for alias, address in maps.items():
        host, _, number = address.rpartition(":") if isinstance(address, str) else ("", "", "")
        if not HOST.fullmatch(host) or not re.fullmatch(r"[1-9][0-9]{0,4}", number) or int(number) > 65535:
            raise ValueError(f"The address of {alias} must look like 203.0.113.10:27015")
    return dict(maps)


def page_url(url):
    if url is not None and (not isinstance(url, str) or not re.fullmatch(r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]{0,200})?", url)):
        raise ValueError("url must be the public https address of the page")
    return url


def join_addresses(root):
    """(addresses, address of the page or None) for the Discord bot. The addresses also work when the page is off."""
    try:
        raw = json.loads(locate(root, "join.json").read_text(encoding="utf-8"))
        return public_maps(raw["maps"]), page_url(raw.get("url")) if raw.get("enabled") is True else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, None


def load_join(root):
    path = locate(root, "join.json")
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or set(raw) - {"enabled", "bind", "port", "allowed_clients", "title", "maps", "url"} or type(raw.get("enabled", False)) is not bool:
        raise ValueError("Invalid config/join.json")
    if not raw.get("enabled", False):
        return None
    bind, port, clients = listener(raw, 65005)
    heading, maps = raw.get("title", "ARK cluster"), raw.get("maps")
    if not isinstance(heading, str) or not heading.strip() or len(heading) > 60 or not heading.isprintable():
        raise ValueError("title must be 1 to 60 characters")
    maps = public_maps(maps)
    page_url(raw.get("url"))
    return {"bind": str(bind), "port": port, "clients": clients, "title": heading.strip(), "maps": maps}


class JoinPage:
    def __init__(self, ctl, monitor, settings):
        self.ctl, self.monitor, self.settings = ctl, monitor, settings
        self.lock = threading.Lock()
        self.cached, self.built, self.httpd = None, 0, None
        self.rejected = RejectionLog(ctl.say)

    def rows(self):
        """Only these four fields can reach the page."""
        config, now = self.ctl.config, self.ctl.clock()
        health = config.get("health", {})
        with self.monitor.lock:
            records = dict(self.monitor.records) if health.get("enabled") else {}
        rows = []
        for alias, address in self.settings["maps"].items():
            spec, record = config["servers"].get(alias), records.get(alias, {})
            if not spec or not spec.get("enabled", True):
                continue
            fresh = record.get("spec") == spec and now - record.get("sample_time", -1e20) <= health.get("stale_after_seconds", 180)
            state = STATES.get(record.get("status"), "Status unknown") if fresh else "Status unknown"
            if state == "Offline" and self.ctl.asleep(alias):
                state = "Asleep"
            rows.append({"name": title(alias), "address": address, "state": state, "players": record.get("players") if state == "Online" else None})
        return rows

    def render(self):
        text = html.escape
        cards = []
        for row in self.rows():
            count = row["players"]
            state = row["state"] + ("" if count is None else f" · {count} player{'' if count == 1 else 's'}")
            button = "" if row["state"] in ("Offline", "Asleep", "Starting") or not numeric(row["address"]) else f'<a href="steam://connect/{text(row["address"])}" aria-label="Join {text(row["name"])}">Join</a>'
            cards.append(f'<article><div><h2>{text(row["name"])}</h2><p class="{"online" if row["state"] == "Online" else "state"}">{state}</p>'
                         f'<code>{text(row["address"])}</code></div><div class="do">{button}<button data-address="{text(row["address"])}" aria-label="Copy the address of {text(row["name"])}">Copy address</button></div></article>')
        heading = text(self.settings["title"])
        return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<meta http-equiv="refresh" content="60"><title>{heading}</title><link rel="stylesheet" href="join.css"><script src="join.js" defer></script></head><body><main><h1>{heading}</h1>'
                + ("".join(cards) or "<p>No maps to show.</p>")
                + "<section><h2>Add a map once, then always find it</h2><ol><li>Copy the address of the map.</li><li>Open Favorites in the server window of Steam, "
                  "choose the button to add a server, and paste the address.</li><li>Start ARK, choose Join ARK and filter on Favorites.</li></ol>"
                  '<a href="steam://open/servers">Open Steam servers</a></section>'
                  '<p class="tip">Do you already have a survivor? Join the map where you left it, and travel to another map through an obelisk. '
                  "Joining another map directly starts a new survivor there.</p>"
                  '<p class="tip">Does the button do nothing? In Steam, open View &gt; Game Servers. '
                  "Steam can refuse a Join button for ARK; the favorites always work.</p></main></body></html>").encode()

    def page(self):
        with self.lock:
            now = self.ctl.clock()
            if self.cached is None or now - self.built >= CACHE_SECONDS:
                self.cached, self.built = self.render(), now
            return self.cached

    def start(self):
        join = self

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version, sys_version = "join", ""

            def log_message(self, *_):
                pass

            def setup(self):
                self.request.settimeout(8)
                super().setup()

            def do_GET(self):
                if self.path == "/":
                    code, body, kind = 200, join.page(), "text/html; charset=utf-8"
                elif self.path == "/join.css":
                    code, body, kind = 200, STYLE.encode(), "text/css; charset=utf-8"
                elif self.path == "/join.js":
                    code, body, kind = 200, SCRIPT.encode(), "text/javascript; charset=utf-8"
                else:
                    code, body, kind = 404, b"Not found", "text/plain; charset=utf-8"
                self.send_response(code)
                for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", f"max-age={CACHE_SECONDS}"),
                                    ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                                    ("Content-Security-Policy", "default-src 'none'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        self.httpd = BoundedServer((self.settings["bind"], self.settings["port"]), Handler, clients=self.settings["clients"], say=self.ctl.say, rejected=self.rejected)
        threading.Thread(target=self.httpd.serve_forever, name="ark-join", daemon=True).start()

    def close(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


def numeric(address):
    """Steam stopped accepting names in its connect links, so those only get an address to copy."""
    try:
        ipaddress.ip_address(address.rpartition(":")[0])
        return True
    except ValueError:
        return False


def start_join(ctl, monitor, root):
    """A mistake in this optional page must never take the controller down."""
    try:
        settings = load_join(root)
        if settings is None:
            return None
        page = JoinPage(ctl, monitor, settings)
        page.start()
    except (ValueError, OSError) as exc:
        detail = "config/join.json is not valid JSON" if isinstance(exc, (json.JSONDecodeError, UnicodeError)) else \
            f"{exc.strerror or type(exc).__name__}; check whether the port is free" if isinstance(exc, OSError) else str(exc)
        ctl.say(f"Join page not started: {detail}")
        return None
    unknown = [alias for alias in settings["maps"] if alias not in ctl.config["servers"]]
    ctl.say("Join page enabled." + (f" Not in the configuration, so not shown: {', '.join(unknown)}." if unknown else "")
            + ("" if ctl.config.get("health", {}).get("enabled") else " Turn on health monitoring to show which maps are online."))
    return page
