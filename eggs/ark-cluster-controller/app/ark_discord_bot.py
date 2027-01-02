# SPDX-License-Identifier: GPL-3.0-only
"""A Discord bot for members of one server: see and join the maps, and start, stop, restart or save them.

What somebody may do depends only on the roles that Discord sends with every command, and on one
table per action in the configuration. The bot makes an outgoing connection, so nothing has to be
reachable from the internet. Every action goes through the normal operations with all their checks;
skipping the player check is not possible from Discord.
"""
import base64
import collections
import hashlib
import json
import re
import secrets
import select
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.request

from ark_access import acting
from ark_activity import title
from ark_integrations import USER_AGENT
from ark_maintenance import player_settings
from ark_player_list import parse_online

ACTIONS = ("start", "ask", "stop", "restart", "save", "day", "players")
DEFAULTS = {"enabled": False, "guild": None, "roles": {}}
SNOWFLAKE = re.compile(r"[0-9]{15,22}")
API = "https://discord.com/api/v10"
GATEWAY = ("gateway.discord.gg", 443, "/?v=10&encoding=json")
AGENT = f"DiscordBot (https://github.com/CoyWorks/Pterodactyl-Custom-Eggs, {USER_AGENT.rpartition('/')[2] or '1'})"
MAX_MESSAGE = 8 * 1024 * 1024
ASK_SECONDS = 1800
FOLLOW_SECONDS = 13 * 60  # Discord accepts answers for 15 minutes
PER_MINUTE = 10
REFUSED = {4004: "Discord does not accept the token; make a new one and put it in secrets/discord-bot.key"}
HIDDEN = 64
DONE = {"start": "starting", "stop": "stopped", "restart": "restarting", "save": "saved", "day": "set to morning. Rain and fog should stop too, but not every map listens to that"}


def bot_settings(config):
    raw = config.get("discord_bot", {})
    if not isinstance(raw, dict) or set(raw) - set(DEFAULTS):
        raise ValueError("discord_bot can only have enabled, guild and roles")
    value = {**DEFAULTS, **raw}
    if type(value["enabled"]) is not bool:
        raise ValueError("discord_bot.enabled must be true or false")
    if value["guild"] is not None and not (isinstance(value["guild"], str) and SNOWFLAKE.fullmatch(value["guild"])):
        raise ValueError("discord_bot.guild must be the ID of a Discord server, between quotes")
    if not isinstance(value["roles"], dict) or set(value["roles"]) - set(ACTIONS):
        raise ValueError("discord_bot.roles can only have start, ask, stop, restart, save, day and players")
    for action, table in value["roles"].items():
        if not isinstance(table, dict) or len(table) > 50:
            raise ValueError(f"discord_bot.roles.{action} must be a table of roles, at most 50")
        for role, maps in table.items():
            # A map that no longer exists gives no right; it must not block other changes.
            if not SNOWFLAKE.fullmatch(role) or maps != "all" and not (isinstance(maps, list) and maps and all(isinstance(name, str) for name in maps)):
                raise ValueError(f'discord_bot.roles.{action} needs role IDs, each with "all" or a list of maps')
    return value


def plain(text):
    """A name from elsewhere, without any meaning in Discord."""
    return re.sub(r"([\\\\*_~`|>\[\]()<@#:])", r"\\\1", text)


class Closed(RuntimeError):
    def __init__(self, code=None):
        super().__init__(f"connection closed ({code})" if code else "connection closed")
        self.code = code


class Refused(RuntimeError):
    """An answer of the Discord API that is not a success. Never contains an address: those can hold keys."""

    def __init__(self, code):
        super().__init__(f"Discord answered HTTP {code}")
        self.code = code


def secure(host, port):
    sock = socket.create_connection((host, port), timeout=20)
    try:
        return ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    except BaseException:
        sock.close()
        raise


class WebSocket:
    """The client side of RFC 6455, as far as Discord needs it. Used by one thread."""

    def __init__(self, address, *, connect=secure, clock=time.monotonic):
        host, port, path = address
        self.clock, self.raw, self.parts, self.size = clock, bytearray(), None, 0
        self.sock = connect(host, port)
        try:
            key = base64.b64encode(secrets.token_bytes(16)).decode()
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: {AGENT}\r\n\r\n").encode())
            while b"\r\n\r\n" not in self.raw:
                block = self.sock.recv(4096)
                if not block or len(self.raw) > 16384:
                    raise Closed()
                self.raw += block
            head, _, rest = bytes(self.raw).partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in lines[1:])}
            proof = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            if lines[0].split(" ")[1:2] != ["101"] or headers.get("sec-websocket-accept") != proof:
                raise Closed()
            self.raw = bytearray(rest)
        except BaseException:
            self.sock.close()
            raise

    def frame(self, kind, data):
        size = len(data)
        head = bytes([0x80 | kind]) + (bytes([0x80 | size]) if size < 126 else struct.pack("!BH", 0xFE, size) if size < 65536 else struct.pack("!BQ", 0xFF, size))
        mask = secrets.token_bytes(4)
        self.sock.sendall(head + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(data)))

    def send(self, data):
        self.frame(1, json.dumps(data).encode())

    def next_frame(self):
        """(final, kind, data), or None when more has to arrive first."""
        raw = self.raw
        if len(raw) < 2:
            return None
        size, start = raw[1] & 0x7F, 2
        if raw[0] & 0x70 or raw[1] & 0x80:
            raise Closed(1002)
        if size > 125:
            width = 2 if size == 126 else 8
            if len(raw) < 2 + width:
                return None
            size, start = int.from_bytes(raw[2:2 + width], "big"), 2 + width
        if size + self.size > MAX_MESSAGE:
            raise Closed(1009)
        if len(raw) < start + size:
            return None
        frame = bool(raw[0] & 0x80), raw[0] & 0x0F, bytes(raw[start:start + size])
        del raw[:start + size]
        return frame

    def receive(self, seconds):
        """The next message, or None when nothing came within this time."""
        deadline = self.clock() + seconds
        while True:
            while (frame := self.next_frame()) is not None:
                final, kind, data = frame
                if kind == 8:
                    raise Closed(int.from_bytes(data[:2], "big") if len(data) > 1 else None)
                if kind == 9:
                    self.frame(10, data)
                elif kind in (0, 1, 2):
                    self.parts = (self.parts or b"") + data
                    self.size = len(self.parts)
                    if final:
                        text, self.parts, self.size = self.parts, None, 0
                        return json.loads(text)
            left = deadline - self.clock()
            if left <= 0:
                return None
            if not getattr(self.sock, "pending", lambda: 0)() and not select.select([self.sock], [], [], left)[0]:
                return None
            try:
                block = self.sock.recv(65536)
            except (ssl.SSLWantReadError, TimeoutError):
                continue
            if not block:
                raise Closed()
            self.raw += block

    def close(self):
        try:
            self.frame(8, struct.pack("!H", 1000))
        except OSError:
            pass
        self.sock.close()


class Bot:
    def __init__(self, ctl, monitor, key_path, store=None, *, mods=None, addresses=lambda: ({}, None), connect=secure, opener=None, clock=time.monotonic, sleep=None):
        self.ctl, self.monitor, self.key_path, self.store, self.connect, self.clock = ctl, monitor, key_path, store, connect, clock
        self.open = opener or urllib.request.build_opener(NoRedirect()).open
        self.mods, self.addresses = mods, addresses
        self.stop_event, self.wake = threading.Event(), threading.Event()
        self.pause = sleep or self.stop_event.wait
        self.app = self.name = self.error = None
        self.connected = self.told = False
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(16)
        self.asked = {}  # token -> {"map", "user", "name", "until"}
        self.recent = {}  # user -> times of the last minute
        self.reasons = None  # refusals of the operation that this bot runs now
        self.cache = None
        self.thread = None

    # --- Connection ---

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-discord-bot", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        self.wake.set()

    def settings(self):
        return bot_settings(self.ctl.config)

    def token(self):
        try:
            text = self.key_path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            return None
        return text if re.fullmatch(r"[A-Za-z0-9_.-]{40,120}", text) else None

    def loop(self):
        failures = 0
        while not self.stop_event.is_set():
            settings, token = self.settings(), self.token()
            if settings["enabled"] and token:
                began, ended = self.clock(), False
                try:
                    self.session(token)
                    self.error, ended = None, True
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    self.error = (REFUSED[4004] if isinstance(exc, Refused) and code == 401 else REFUSED.get(code) if isinstance(exc, Closed) and code in REFUSED
                                  else str(exc) if isinstance(exc, (Closed, Refused)) else f"no connection with Discord ({type(exc).__name__})")
                failures = 0 if ended or self.clock() - began > 600 else failures + 1
                refused = self.error == REFUSED[4004]
                # Discord closes every connection now and then. Only a new one that fails is worth telling.
                if not ended and (failures == 1 or refused and not failures):
                    self.told = False
                    self.ctl.say(f"Discord bot: {self.error}{'' if refused else '; connecting again'}.")
                self.connected = False
                # Changed settings or another token are tried at once.
                until = self.clock() + (3600 if refused else min(300, 5 * 2 ** min(failures, 6)) if self.error and failures else 1)
                while not self.stop_event.is_set() and self.clock() < until and (self.settings()["enabled"], self.token()) == (True, token):
                    self.wake.wait(2)
                    self.wake.clear()
            else:
                self.told = False
                self.error = None if not settings["enabled"] else "secrets/discord-bot.key is missing or does not contain a bot token"
                self.wake.wait(5)
                self.wake.clear()

    def session(self, token):
        """Stay connected until something changes or the connection ends."""
        socket_ = WebSocket(GATEWAY, connect=self.connect, clock=self.clock)
        try:
            hello = socket_.receive(20)
            if not hello or hello.get("op") != 10:
                raise Closed()
            every = max(1, hello["d"]["heartbeat_interval"] / 1000)
            # No intents: the bot sees only its own commands, never messages or members.
            socket_.send({"op": 2, "d": {"token": token, "intents": 0, "properties": {"os": "linux", "browser": "ark-controller", "device": "ark-controller"}}})
            sequence, answered, beat, known, retry = None, True, self.clock() + every * .5, None, 0
            while not self.stop_event.is_set():
                settings = self.settings()
                if not settings["enabled"] or self.token() != token:
                    if known:
                        self.commands(known[0], [])
                    return
                wanted = (settings["guild"], self.maps()) if settings["guild"] else None
                if self.app and self.connected and wanted != known and self.clock() >= retry:
                    try:
                        if known and (not wanted or wanted[0] != known[0]):
                            self.commands(known[0], [])
                            known = None
                        if wanted:
                            self.commands(wanted[0], self.described(wanted[1]))
                        known, self.error = wanted, None
                    except (Refused, OSError) as exc:
                        self.error = "the bot may not add commands in that Discord server; invite it again" if getattr(exc, "code", 0) in (403, 404) else "the commands could not be stored in Discord"
                        retry = self.clock() + 60
                if self.clock() >= beat:
                    if not answered:
                        raise Closed()
                    socket_.send({"op": 1, "d": sequence})
                    answered, beat = False, self.clock() + every
                message = socket_.receive(min(2, max(0, beat - self.clock())))
                if message is None:
                    continue
                op = message.get("op")
                if message.get("s") is not None:
                    sequence = message["s"]
                if op == 11:
                    answered = True
                elif op == 1:
                    answered, beat = True, self.clock()
                elif op in (7, 9):
                    self.pause(2)
                    raise Closed()
                elif op == 0 and message.get("t") == "READY":
                    self.app, self.name = message["d"]["application"]["id"], message["d"]["user"]["username"]
                    self.connected, self.error = True, None
                    if not self.told:
                        self.told = True
                        self.ctl.say(f"Discord bot: connected as {self.name}.")
                elif op == 0 and message.get("t") == "INTERACTION_CREATE":
                    self.spawn(message["d"])
        finally:
            socket_.close()

    def call(self, method, path, body=None, *, token=True):
        data = None if body is None else json.dumps(body).encode()
        headers = {"User-Agent": AGENT, "Content-Type": "application/json", **({"Authorization": f"Bot {self.token()}"} if token else {})}
        for last in (False, True):
            try:
                with self.open(urllib.request.Request(API + path, data=data, headers=headers, method=method), timeout=10) as response:
                    raw = response.read(4 * 1024 * 1024)
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as exc:
                code = exc.code
                try:
                    wait = float(exc.headers.get("Retry-After") or 1)
                except ValueError:
                    wait = 1
                exc.close()
                if code != 429 or last or not 0 <= wait <= 5:
                    raise Refused(code) from None
                self.pause(wait)

    # --- Commands ---

    def maps(self):
        return tuple(alias for alias, spec in self.ctl.servers.items() if spec.get("enabled", True))[:25]  # a list in Discord has at most 25

    def commands(self, guild, commands):
        self.call("PUT", f"/applications/{self.app}/guilds/{guild}/commands", commands)

    @staticmethod
    def described(maps):
        choice = [{"type": 3, "name": "map", "description": "Which map", "required": True, "choices": [{"name": title(alias)[:100], "value": alias} for alias in maps]}]
        texts = {"start": "Start a map, or ask for it", "stop": "Save and stop a map when nobody is online",
                 "restart": "Save and restart a map when nobody is online", "save": "Save the world of a running map",
                 "day": "Make it morning on a running map, and stop rain and fog"}
        return [{"name": "ark", "type": 1, "description": "The ARK maps of this server", "contexts": [0], "options": [
            {"type": 1, "name": "status", "description": "Which maps are running, and how many people play"},
            {"type": 1, "name": "join", "description": "How to join a map"},
            {"type": 1, "name": "players", "description": "Who is playing now"},
            *({"type": 1, "name": name, "description": text, "options": choice} for name, text in texts.items() if maps)]}]

    def spawn(self, data):
        if not self.slots.acquire(blocking=False):
            return  # Discord tells the member that there was no answer

        def work():
            try:
                self.handle(data)
            except Exception as exc:
                self.ctl.say(f"Discord bot: a command could not be answered ({type(exc).__name__}).")
            finally:
                self.slots.release()
        threading.Thread(target=work, name="ark-discord-command", daemon=True).start()

    def reply(self, data, kind, text=None, *, hidden=False, buttons=None):
        body = {"type": kind}
        if text is not None:
            body["data"] = {"content": text[:1900], "allowed_mentions": {"parse": []}, "components": buttons or [], **({"flags": HIDDEN} if hidden else {})}
        self.call("POST", f"/interactions/{data['id']}/{data['token']}/callback", body, token=False)

    def edit(self, data, text, buttons=()):
        self.call("PATCH", f"/webhooks/{self.app}/{data['token']}/messages/@original", {"content": text[:1900], "components": list(buttons), "allowed_mentions": {"parse": []}}, token=False)

    def tell(self, data, user, text):
        """A new message that gives this person a notification."""
        self.call("POST", f"/webhooks/{self.app}/{data['token']}", {"content": f"<@{user}> {text}"[:1900], "allowed_mentions": {"parse": [], "users": [user]}}, token=False)

    def may(self, action, roles, alias):
        table = self.settings()["roles"].get(action, {})
        return any(maps == "all" or alias in maps for role, maps in table.items() if role in roles)

    def too_fast(self, user):
        now = self.clock()
        with self.lock:
            self.recent = {who: times for who, times in self.recent.items() if times[-1] > now - 60}
            times = self.recent.setdefault(user, collections.deque(maxlen=PER_MINUTE + 1))
            times.append(now)
            return len(times) > PER_MINUTE and times[0] > now - 60

    def handle(self, data):
        settings, member = self.settings(), data.get("member")
        if not settings["enabled"] or not member or data.get("guild_id") != settings["guild"] or data.get("type") not in (2, 3):
            return
        user = member["user"]["id"]
        name = (re.sub(r"[^A-Za-z0-9._-]", "", member["user"]["username"])[:32] or user) + " (Discord)"
        roles = {*member["roles"], settings["guild"]}  # @everyone has the ID of the server
        if self.too_fast(user):
            self.reply(data, 4, "Too many commands; wait a minute.", hidden=True)
        elif data["type"] == 3:
            self.decide(data, user, name, roles)
        else:
            part = data["data"]["options"][0]
            if part["name"] == "status":
                self.reply(data, 4, self.status(), hidden=True)
            elif part["name"] in ("join", "players"):
                maps = [alias for alias in self.maps() if part["name"] == "join" or self.may("players", roles, alias)]
                if not maps and part["name"] == "players":
                    self.reply(data, 4, "You may not see who is playing. Ask an administrator for the right role.", hidden=True)
                    return
                self.reply(data, 5, "", hidden=True)  # asking the maps or Steam can take longer than Discord waits
                if part["name"] == "players":
                    self.edit(data, self.playing(maps))
                    return
                addresses, page = self.addresses()
                button = [{"type": 1, "components": [{"type": 2, "style": 5, "label": "Open join page", "url": page}]}] if page else []
                self.edit(data, self.joining(maps, addresses), button)
            elif part["name"] in DONE:
                self.order(data, part["name"], part["options"][0]["value"], user, name, roles)

    def order(self, data, action, alias, user, name, roles):
        if alias not in self.maps():
            self.reply(data, 4, "This map does not exist any more.", hidden=True)
        elif self.may(action, roles, alias):
            self.reply(data, 5)
            self.carry_out(data, action, alias, user, name)
        elif action == "start" and self.may("ask", roles, alias):
            self.ask(data, alias, user, name)
        else:
            self.ctl.say(f"Discord bot: {name} may not {action} {alias}.")
            self.reply(data, 4, f"You may not {'make it day on' if action == 'day' else action} {title(alias)}. Ask an administrator for the right role.", hidden=True)

    # --- Asking for a start ---

    def ask(self, data, alias, user, name):
        state = self.record(alias).get("panel_state")  # the panel itself can be too slow for Discord
        if state in ("running", "starting"):
            self.reply(data, 4, f"**{title(alias)}** is already {state}.", hidden=True)
            return
        now = self.clock()
        with self.lock:
            self.asked = {key: item for key, item in self.asked.items() if item["until"] > now}
            double = any(item["map"] == alias and item["user"] == user for item in self.asked.values()) or len(self.asked) >= 50
            token = secrets.token_hex(12)
            if not double:
                self.asked[token] = {"map": alias, "user": user, "name": name, "until": now + ASK_SECONDS}
        if double:
            self.reply(data, 4, "There is already a question for this map that nobody answered yet.", hidden=True)
            return
        buttons = [{"type": 1, "components": [{"type": 2, "style": 3, "label": "Start", "custom_id": f"ark:yes:{token}"},
                                              {"type": 2, "style": 2, "label": "Not now", "custom_id": f"ark:no:{token}"}]}]
        self.reply(data, 4, f"<@{user}> asks to start **{title(alias)}**. Somebody who may start maps can answer within 30 minutes.", buttons=buttons)

    def decide(self, data, user, name, roles):
        answer, _, token = data["data"]["custom_id"].removeprefix("ark:").partition(":")
        with self.lock:
            item = self.asked.get(token)
            if item and item["until"] <= self.clock():
                item = self.asked.pop(token) and None
            allowed = bool(item) and (self.may("start", roles, item["map"]) or answer == "no" and user == item["user"])
            if allowed:
                del self.asked[token]  # only the first answer counts
        if not item:
            self.reply(data, 7, "This question is over. Use `/ark start` again.")
        elif not allowed:
            self.reply(data, 4, "You may not answer this.", hidden=True)
        elif answer != "yes":
            self.reply(data, 7, f"Starting **{title(item['map'])}** for <@{item['user']}>: not now, says <@{user}>.")
        else:
            self.reply(data, 7, f"<@{user}> agreed: **{title(item['map'])}** is being started for <@{item['user']}>.")
            self.carry_out(data, "start", item["map"], item["user"], name)

    # --- Doing it ---

    def state(self, alias):
        try:
            return self.ctl.state(alias)
        except (RuntimeError, OSError, ValueError, KeyError):
            return "unknown"

    def carry_out(self, data, action, alias, user, name):
        until = self.clock() + FOLLOW_SECONDS
        ok, text = self.perform(action, alias, name)
        began = self.clock()
        self.edit(data, text)
        if ok and action in ("start", "restart"):
            self.follow(data, alias, user, began, until)

    def perform(self, action, alias, name):
        """(done, text for Discord). The same gates as the dashboard, without force."""
        label = f"**{title(alias)}**"
        if not self.ctl.lock.acquire(timeout=10):
            return False, f"{label}: the controller is busy with something else. Try again in a few minutes."
        try:
            if not self.ctl.enabled or self.ctl.reserved():
                return False, f"{label}: not possible now, because of maintenance."
            if alias not in self.maps():
                return False, "This map does not exist any more."
            if action in ("stop", "restart") and not player_settings(self.ctl.config)["enabled"]:
                return False, f"{label}: a stop or restart needs the player check, which is turned off."
            state = self.state(alias)
            if state == "unknown":
                return False, f"{label}: the panel does not answer. Try again later."
            if action == "start" and state != "offline":
                return False, f"{label} is already {state}." if state != "stopping" else f"{label} is still stopping. Try again in a minute."
            if action != "start" and state != "running":
                return False, f"{label} is offline." if state == "offline" else f"{label} is still {state}. Try again later."
            self.ctl.say(f"Discord bot: {action} {alias} requested by {name}.")
            self.reasons = []
            with acting(name):
                try:
                    ok = self.ctl.make_day([alias], source="discord") if action == "day" else self.ctl.run(action, [alias], source="discord")
                except (RuntimeError, OSError, ValueError, KeyError) as exc:
                    self.ctl.say(f"Discord bot: {action} {alias} failed ({type(exc).__name__}).")
                    ok = False
            if ok:
                return True, f"{label} is {DONE[action]}."
            return False, f"{label}: {self.reasons[0] if self.reasons else action + ' failed or was refused; an administrator can see why in the dashboard'}."
        finally:
            self.reasons = None
            self.ctl.lock.release()

    def hear(self, event):
        """Called for every event, in the thread of the operation."""
        if self.reasons is not None and event.get("kind") == "maintenance_blocked":
            self.reasons.append({"players present": "somebody is playing, so it stays on",
                                 "player count unknown": "the number of players is unknown, so it stays on"}.get(event.get("reason"), "it cannot stop now"))
        elif self.reasons is not None and event.get("kind") == "restart_failed":
            self.reasons.append("the restart did not finish, so the map can be offline now. An administrator has to look at it")

    def record(self, alias):
        with self.monitor.lock:
            return dict(self.monitor.records.get(alias, {}))

    def follow(self, data, alias, user, began, until):
        """Tell who asked when the map can be joined. That takes several minutes."""
        health, spec = self.ctl.config.get("health", {}), self.ctl.servers.get(alias, {})
        if not health.get("enabled") or not spec.get("query_host"):
            return
        self.edit(data, f"**{title(alias)}** is starting. That takes several minutes; you get a message here when you can join.")
        while self.clock() < until and not self.pause(10):
            record = self.record(alias)
            if record.get("sample_time", float("-inf")) <= began:
                continue
            if record.get("status") == "ready":
                self.tell(data, user, f"**{title(alias)}** is ready. Have fun!")
                return
            if record.get("status") in ("unexpected-offline", "offline"):
                self.edit(data, f"**{title(alias)}** did not come up, or was stopped again.")
                return
        if not self.stop_event.is_set():
            self.edit(data, f"**{title(alias)}** is still starting. Use `/ark status` to see when it is ready.")

    def joining(self, maps, addresses):
        if not any(alias in addresses for alias in maps):
            return "The addresses of the maps are not filled in yet. Ask an administrator."
        try:
            lists = {alias: item["mods"] for alias, item in self.mods.lists().items() if item["mods"] and alias in addresses}
            names = self.mods.details(list(dict.fromkeys(number for mods in lists.values() for number in mods)))
        except Exception:  # Steam or the panel does not answer; the address is what matters
            lists, names = {}, {}
        lines = ["**How to join**"]
        for alias in maps:
            if alias in addresses:
                lines += [f"{self.line(alias)}", f"`{addresses[alias]}`"]
        lines += ["", "In Steam, open View > Game Servers > Favorites and add the address. Then start ARK, choose Join ARK and filter on Favorites.",
                  "Do you already have a survivor? Join the map where you left it, and travel through an obelisk."]
        mods = {tuple(sorted(numbers)) for numbers in lists.values()}
        for alias, numbers in lists.items():
            text = ", ".join(plain((names.get(number) or {}).get("title") or number) for number in numbers)
            lines.append(f"Mods{'' if len(mods) == 1 else ' of ' + title(alias)}: {text}")
            if len(mods) == 1:
                break
        return "\n".join(lines)

    def playing(self, maps):
        """Names only, asked now and never stored. IDs stay here."""
        lines = ["**Playing now**"]
        for alias in maps:
            try:
                if self.ctl.state(alias) != "running":
                    continue
                reply = self.ctl.rcon.list_players(alias, self.ctl.servers[alias], timeout=5)
                names = [plain(name) or "?" for _, name in parse_online(reply)]
                rest = [row for row in reply.decode("utf-8", "replace").splitlines() if row.strip()]
                if len(rest) != len(names) and not (len(rest) == 1 and rest[0].strip().casefold() == "no players connected"):
                    raise RuntimeError("not recognized")
                text = ", ".join(names) or "nobody"
            except Exception:
                text = "could not be read; the map may still be loading"
            lines.append(f"**{title(alias)}**: {text}")
        return "\n".join(lines) if len(lines) > 1 else "No map is running."

    def line(self, alias):
        texts = {"ready": "🟢 ready", "running-unverified": "🟢 running", "starting": "🟡 starting", "stopping": "🟡 stopping", "offline": "⚪ offline",
                 "offline-unclassified": "⚪ offline", "unexpected-offline": "🔴 offline, unexpected", "unreachable": "🔴 does not respond", "degraded": "🟡 running, with a problem"}
        record = self.record(alias)
        players, status = record.get("players"), record.get("status")
        online = f", {players} online" if status in ("ready", "running-unverified") and type(players) is int else ""
        asleep = status in ("offline", "offline-unclassified") and self.ctl.asleep(alias)
        return f"**{title(alias)}**: {'💤 asleep; start it to play' if asleep else texts.get(status, 'unknown') + online}"

    def status(self):
        lines = [self.line(alias) for alias in self.maps()]
        # Discord puts the name of the bot before the first line, so the list starts on the next one.
        return "\n".join(["**Status of the maps**", *lines]) if lines else "There are no maps."

    # --- Dashboard and console ---

    def view(self):
        settings, found = self.settings(), {"guilds": [], "roles": []}
        if self.connected:
            stamp = (self.app, settings["guild"])
            if self.cache and self.cache[0] == stamp and self.clock() - self.cache[1] < 30:
                found = self.cache[2]
            else:
                try:
                    found["guilds"] = [{"id": item["id"], "name": item["name"]} for item in self.call("GET", "/users/@me/guilds")]
                    if any(item["id"] == settings["guild"] for item in found["guilds"]):
                        roles = sorted(self.call("GET", f"/guilds/{settings['guild']}/roles"), key=lambda item: -item["position"])
                        found["roles"] = [{"id": item["id"], "name": item["name"]} for item in roles if not item.get("managed")]
                    self.cache = (stamp, self.clock(), found)
                except (Refused, OSError, ValueError):
                    self.cache = None
        return {"enabled": settings["enabled"], "token": bool(self.token()), "connected": self.connected, "name": self.name, "error": self.error,
                "invite": f"https://discord.com/oauth2/authorize?client_id={self.app}&scope=bot+applications.commands&permissions=0" if self.app else None,
                "guild": settings["guild"], **found, "tables": {action: settings["roles"].get(action, {}) for action in ACTIONS}, "maps": list(self.maps())}

    def change(self, edit):
        def work(config):
            section = config.setdefault("discord_bot", {})
            edit(section)
            bot_settings(config)
        self.store.change(work)
        self.cache = None
        self.wake.set()

    def turn(self, on):
        if type(on) is not bool:
            raise ValueError("Invalid request")
        if on and not self.token():
            raise ValueError("First put the token of the bot in secrets/discord-bot.key")
        if on:
            try:
                self.key_path.chmod(0o600)  # a file that was made in the panel is readable for others
            except OSError:
                pass
        self.change(lambda section: section.update(enabled=on))

    def choose(self, guild):
        """Roles belong to one Discord server, so another server starts with empty tables."""
        if not isinstance(guild, str) or guild not in [item["id"] for item in self.view()["guilds"]]:
            raise ValueError("The bot is not in this Discord server")

        def edit(section):
            if section.get("guild") != guild:
                section.update(guild=guild, roles={})
        self.change(edit)

    def allow(self, action, role, maps):
        """maps: "all", a list, or an empty list to remove the role from this table."""
        if action not in ACTIONS or not isinstance(role, str) or maps != "all" and (not isinstance(maps, list) or any(name not in self.ctl.servers for name in maps)):
            raise ValueError("Choose a role and maps")
        if maps and role not in [item["id"] for item in self.view()["roles"]]:
            raise ValueError("This role does not exist in Discord")

        def edit(section):
            table = section.setdefault("roles", {}).setdefault(action, {})
            if maps:
                table[role] = maps if maps == "all" else sorted(set(maps))
            else:
                table.pop(role, None)
        self.change(edit)

    def show(self):
        view = self.view()
        self.ctl.say("Discord bot: " + ("off" if not view["enabled"] else f"connected as {view['name']}" if view["connected"] else "not connected")
                     + (f"; {view['error']}" if view["error"] else "") + ".")
        names = {item["id"]: item["name"] for item in view["roles"]}
        for action, table in view["tables"].items():
            for role, maps in table.items():
                self.ctl.say(f"{action}: {names.get(role, role)}: {maps if maps == 'all' else ', '.join(maps)}")

    def check_row(self):
        if not self.token():
            return "FAIL", "secrets/discord-bot.key is missing or does not contain a bot token"
        if not self.connected or self.error:
            return "FAIL", f"Discord bot: {self.error or 'not connected'}"
        if not self.settings()["guild"]:
            return "WARN", "Discord bot: choose a Discord server on the Discord page of the dashboard"
        return "OK", f"Discord bot is connected as {self.name}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
