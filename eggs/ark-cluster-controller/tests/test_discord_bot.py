import base64
import copy
import hashlib
import io
import json
import pathlib
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.error

import paths  # noqa: F401
from ark_discord_bot import API, Bot, Closed, WebSocket, bot_settings
from ark_join import join_addresses
from test_controller import CONFIG, module
from test_maintenance import FakeRcon

GUILD, PLAYER, CREW, OTHER = "100000000000000000", "200000000000000001", "200000000000000002", "200000000000000003"
ANNA, BEN = "300000000000000001", "300000000000000002"
ISLAND, RAGNAROK = (CONFIG["servers"][name]["id"] for name in ("island", "ragnarok"))
TOKEN = "SECRET" + "x" * 60


class Discord:
    """The REST side of Discord."""

    def __init__(self):
        self.calls, self.fail = [], {}

    def open(self, request, timeout):
        path = request.full_url.removeprefix(API)
        body = json.loads(request.data) if request.data else None
        self.calls.append((request.get_method(), path, body, request.get_header("Authorization")))
        for part, codes in self.fail.items():
            if part in path and codes:
                raise urllib.error.HTTPError(request.full_url, codes.pop(0), "no", {"Retry-After": "0.1"}, io.BytesIO())
        answer = ([{"id": GUILD, "name": "Our server"}] if path.endswith("/guilds") else
                  [{"id": GUILD, "name": "@everyone", "position": 0}, {"id": PLAYER, "name": "Player", "position": 1}, {"id": CREW, "name": "Crew", "position": 2},
                   {"id": OTHER, "name": "Some bot", "position": 3, "managed": True}] if path.endswith("/roles") else {})
        return io.BytesIO(json.dumps(answer).encode())

    def texts(self):
        return [(body.get("data") or body).get("content") for _, path, body, _ in self.calls if "/callback" in path or "/webhooks/" in path]

    def last(self):
        return self.calls[-1][2].get("data") or self.calls[-1][2]


class BotCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, self.events, self.said = 10_000, [], []
        self.api, self.discord = FakeRcon(), Discord()
        config = copy.deepcopy(CONFIG)
        config.update(players={"enabled": True, "warnings_seconds": []}, health={"enabled": True}, discord_bot={"enabled": True, "guild": GUILD, "roles": {
            "start": {CREW: "all"}, "ask": {PLAYER: ["ragnarok"]}, "stop": {CREW: ["island"]}, "save": {CREW: "all"}}})
        for number, spec in enumerate(config["servers"].values()):
            spec.update(rcon_host="172.18.0.1", rcon_port=27020 + number, query_host="172.18.0.1", query_port=27100 + number)
        module.validate_config(config)
        self.ctl = module.Controller(config, self.api, rcon=self.api, log=self.said.append, sleep=lambda _: None, clock=lambda: self.now, wall=lambda: self.now)
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.now, event=lambda _: None)
        self.key = pathlib.Path(folder.name) / "discord-bot.key"
        self.key.write_text(TOKEN + "\n")
        test = self

        class Store:
            def change(self, edit):
                candidate = copy.deepcopy(test.ctl.config)
                edit(candidate)
                module.validate_config(candidate)
                test.ctl.config, test.ctl.servers = candidate, candidate["servers"]
        self.bot = Bot(self.ctl, self.monitor, self.key, Store(), opener=self.discord.open, clock=lambda: self.now, sleep=self.pause)
        self.bot.app, self.bot.connected = "900", True

        def heard(event):
            self.bot.hear(event)
            self.events.append(event)
        self.ctl.event_sink = heard
        self.later = []

    def pause(self, seconds):
        self.now += seconds
        if self.later:
            self.later.pop(0)()

    def press(self, *words, user=ANNA, roles=(), guild=GUILD):
        """Use /ark WORDS, or press a button when there is one word with a colon."""
        member = {"user": {"id": user, "username": {ANNA: "anna", BEN: "ben"}[user]}, "roles": list(roles)}
        base = {"id": "1", "token": "ONCE", "guild_id": guild, "member": member}
        if ":" in words[0]:
            self.bot.handle({**base, "type": 3, "data": {"custom_id": words[0]}})
        else:
            options = [{"name": "map", "value": words[1]}] if len(words) > 1 else []
            self.bot.handle({**base, "type": 2, "data": {"name": "ark", "options": [{"name": words[0], "type": 1, "options": options}]}})

    def signals(self):
        return [event[:2] for event in self.api.events if event[0] in ("stop", "start", "save")]

    def see(self, alias, **record):
        self.monitor.records[alias] = {"sample_time": self.now, **record}


class RightsTests(BotCase):
    def test_every_action_has_its_own_table(self):
        self.api.states[ISLAND] = self.api.states[RAGNAROK] = "offline"
        for words, roles in ((("start", "island"), [PLAYER]), (("start", "island"), []), (("stop", "ragnarok"), [CREW]), (("save", "island"), [PLAYER]), (("stop", "island"), [PLAYER, OTHER])):
            self.press(*words, roles=roles)
            self.assertIn("You may not", self.discord.last()["content"])
            self.assertEqual(self.discord.last()["flags"], 64)
            self.now += 60
        self.assertEqual(self.signals(), [])
        self.press("start", "island", roles=[CREW])
        self.assertEqual(self.signals(), [("start", ISLAND)])
        done = next(event for event in self.events if event["kind"] == "operation_completed")
        self.assertEqual((done["source"], done["user"], done["maps"]), ("discord", "anna (Discord)", ["island"]))

    def test_everyone_is_a_role_too(self):
        self.ctl.config["discord_bot"]["roles"]["save"] = {GUILD: ["island"]}
        self.press("save", "island")
        self.assertEqual(self.signals(), [("save", ISLAND)])

    def test_other_servers_and_private_messages_are_ignored(self):
        self.press("start", "island", roles=[CREW], guild=OTHER)
        self.press("start", "island", roles=[CREW], guild=None)
        self.bot.handle({"id": "1", "token": "x", "type": 2, "user": {"id": ANNA}, "data": {}})
        self.ctl.config["discord_bot"]["enabled"] = False
        self.press("start", "island", roles=[CREW])
        self.assertEqual((self.discord.calls, self.signals()), ([], []))

    def test_unknown_map_and_too_many_commands(self):
        self.press("start", "nowhere", roles=[CREW])
        self.assertIn("does not exist", self.discord.last()["content"])
        for _ in range(10):
            self.press("status")
        self.assertIn("Too many", self.discord.last()["content"])
        self.press("status", user=BEN)
        self.assertNotIn("Too many", self.discord.last()["content"])
        self.now += 61
        self.press("status")
        self.assertNotIn("Too many", self.discord.last()["content"])


class ActionTests(BotCase):
    def test_start_tells_when_the_map_is_ready(self):
        self.api.states[RAGNAROK] = "offline"
        self.see("ragnarok", status="offline")
        self.later = [lambda: None, lambda: self.see("ragnarok", status="starting"), lambda: self.see("ragnarok", status="ready")]
        self.press("start", "ragnarok", roles=[CREW])
        self.assertEqual(self.discord.last()["content"], f"<@{ANNA}> **Ragnarok** is ready. Have fun!")
        self.assertEqual(self.discord.last()["allowed_mentions"], {"parse": [], "users": [ANNA]})
        self.assertTrue(all(header is None for _, path, _, header in self.discord.calls if "ONCE" in path))

    def test_start_that_fails_or_takes_long(self):
        self.api.states[RAGNAROK] = "offline"
        self.later = [lambda: self.see("ragnarok", status="unexpected-offline")]
        self.press("start", "ragnarok", roles=[CREW])
        self.assertIn("did not come up", self.discord.last()["content"])
        self.api.states[RAGNAROK] = "offline"
        self.press("start", "ragnarok", roles=[CREW])
        self.assertIn("still starting", self.discord.last()["content"])

    def test_stop_never_goes_on_with_players(self):
        self.api.players["island"] = b"0. Somebody, 76561190000000000"
        self.press("stop", "island", roles=[CREW])
        self.assertIn("somebody is playing", self.discord.last()["content"])
        self.assertNotIn(("stop", ISLAND), self.signals())

    def test_stop_saves_first(self):
        self.press("stop", "island", roles=[CREW])
        self.assertEqual(self.signals(), [("save", ISLAND), ("stop", ISLAND)])
        self.assertEqual(self.discord.last()["content"], "**The Island** is stopped.")
        self.press("stop", "island", roles=[CREW])
        self.assertEqual(self.discord.last()["content"], "**The Island** is offline.")

    def test_stop_needs_the_player_check(self):
        self.ctl.config["players"]["enabled"] = False
        self.press("stop", "island", roles=[CREW])
        self.assertIn("player check", self.discord.last()["content"])
        self.assertEqual(self.signals(), [])

    def test_refusals(self):
        self.press("start", "island", roles=[CREW])
        self.assertEqual(self.discord.last()["content"], "**The Island** is already running.")
        self.ctl.enabled = False
        self.press("save", "island", roles=[CREW])
        self.assertIn("maintenance", self.discord.last()["content"])
        self.ctl.enabled = True
        self.api.fail_save = ISLAND
        self.press("save", "island", roles=[CREW])
        self.assertIn("failed or was refused", self.discord.last()["content"])

    def test_nothing_happens_when_discord_does_not_take_the_answer(self):
        self.discord.fail = {"/callback": [404]}
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            self.press("stop", "island", roles=[CREW])
        self.assertEqual(self.signals(), [])

    def test_status(self):
        self.see("island", status="ready", players=2)
        self.see("ragnarok", status="offline")
        self.press("status")
        self.assertEqual(self.discord.last()["content"], "**Status of the maps**\n**The Island**: 🟢 ready, 2 online\n**Ragnarok**: ⚪ offline")
        self.assertEqual(self.discord.last()["flags"], 64)


class DayTests(BotCase):
    def test_day_has_its_own_table(self):
        self.press("day", "island", roles=[CREW])
        self.assertIn("may not make it day", self.discord.last()["content"])
        self.ctl.config["discord_bot"]["roles"]["day"] = {PLAYER: "all"}
        self.api.players["island"] = b"0. Somebody, 76561190000000000"
        self.press("day", "island", roles=[PLAYER])  # players do not stop this
        self.assertIn(("day", ISLAND), self.api.events)
        self.assertIn("set to morning", self.discord.last()["content"])
        self.assertEqual(self.events[-1]["user"], "anna (Discord)")
        self.api.states[ISLAND] = "offline"
        self.press("day", "island", roles=[PLAYER])
        self.assertEqual(self.discord.last()["content"], "**The Island** is offline.")


class RestartTests(BotCase):
    def setUp(self):
        super().setUp()
        self.ctl.config["discord_bot"]["roles"]["restart"] = {CREW: ["ragnarok"]}

    def test_saves_restarts_and_tells(self):
        self.press("restart", "island", roles=[CREW])
        self.assertIn("may not restart", self.discord.last()["content"])
        self.later = [lambda: self.see("ragnarok", status="ready")]
        self.press("restart", "ragnarok", roles=[CREW])
        self.assertEqual(self.signals(), [("save", RAGNAROK), ("stop", RAGNAROK), ("start", RAGNAROK)])
        self.assertIn("is ready", self.discord.last()["content"])

    def test_refused_with_players_or_when_offline(self):
        self.api.players["ragnarok"] = b"0. Somebody, 76561190000000000"
        self.press("restart", "ragnarok", roles=[CREW])
        self.assertIn("somebody is playing", self.discord.last()["content"])
        self.api.states[RAGNAROK] = "offline"
        self.press("restart", "ragnarok", roles=[CREW])
        self.assertIn("is offline", self.discord.last()["content"])
        self.assertEqual(self.signals(), [])

    def test_a_restart_that_stops_halfway_is_told(self):
        power = self.api.power

        def no_start(sid, signal):
            if signal == "start":
                raise RuntimeError("Simulated start error")
            power(sid, signal)
        self.api.power = no_start
        self.press("restart", "ragnarok", roles=[CREW])
        self.assertIn("can be offline now", self.discord.last()["content"])


class LookTests(BotCase):
    def test_players_need_a_role_and_ids_stay_out(self):
        self.press("players", roles=[CREW])
        self.assertIn("may not see", self.discord.last()["content"])
        self.ctl.config["discord_bot"]["roles"]["players"] = {PLAYER: ["island"]}
        self.api.players.update(island=b"0. @everyone_*x*, 76561190000000000\n1. Ben, 76561190000000001", ragnarok=b"0. Hidden, 76561190000000002")
        self.press("players", roles=[PLAYER])
        text = self.discord.last()["content"]
        self.assertEqual(text, "**Playing now**\n**The Island**: \\@everyone\\_\\*x\\*, Ben")
        self.assertEqual(self.discord.calls[-2][2]["data"]["flags"], 64)
        self.assertNotIn("7656", str(self.discord.calls))
        self.api.players["island"] = b"something else"
        self.press("players", roles=[PLAYER])
        self.assertIn("could not be read", self.discord.last()["content"])
        self.api.players["island"] = b"No Players Connected"
        self.press("players", roles=[PLAYER])
        self.assertIn("nobody", self.discord.last()["content"])
        self.api.states[ISLAND] = "offline"
        self.press("players", roles=[PLAYER])
        self.assertEqual(self.discord.last()["content"], "No map is running.")

    def test_join(self):
        self.press("join")
        self.assertIn("not filled in", self.discord.last()["content"])

        class Mods:
            order = {"island": ["1", "2"], "ragnarok": ["2", "1"]}

            def lists(self):
                return {alias: {"mods": mods} for alias, mods in self.order.items()}

            def details(self, ids):
                return {"1": {"title": "S+ [x](http://e)"}}
        known = {"ragnarok": "203.0.113.10:27017", "island": "203.0.113.10:27015", "gone": "203.0.113.10:1"}
        self.bot.addresses, self.bot.mods = lambda: (known, None), Mods()
        self.see("ragnarok", status="ready", players=1)
        self.press("join")
        text = self.discord.last()["content"]
        self.assertIn("**Ragnarok**: 🟢 ready, 1 online\n`203.0.113.10:27017`", text)
        self.assertEqual(text.count("Mods"), 1)
        self.assertIn(r"S+ \[x\]\(http\://e\), 2", text)
        self.assertNotIn("one:1", text)
        self.assertEqual(self.discord.last()["components"], [])
        self.bot.addresses = lambda: (known, "https://play.example.com/")
        self.press("join")
        self.assertEqual(self.discord.last()["components"][0]["components"], [{"type": 2, "style": 5, "label": "Open join page", "url": "https://play.example.com/"}])
        self.bot.mods.order = {"island": ["1"], "ragnarok": ["2"]}
        self.press("join")
        self.assertIn("Mods of Ragnarok: 2", self.discord.last()["content"])
        self.bot.mods = None  # Steam or the panel is down
        self.press("join")
        self.assertIn("203.0.113.10:27017", self.discord.last()["content"])

    def test_addresses_also_without_the_page(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            self.assertEqual(join_addresses(root), ({}, None))
            (root / "config").mkdir()
            for text, expected in (('{"enabled": false, "maps": {"island": "203.0.113.10:27015"}}', {"island": "203.0.113.10:27015"}), ('{"maps": {"island": "x"}}', {}), ("[]", {}), ("{", {})):
                (root / "config/join.json").write_text(text)
                self.assertEqual(join_addresses(root), (expected, None))
            (root / "config/join.json").write_text('{"enabled": true, "url": "https://play.example.com", "maps": {"island": "203.0.113.10:27015"}}')
            self.assertEqual(join_addresses(root)[1], "https://play.example.com")


class AskTests(BotCase):
    def setUp(self):
        super().setUp()
        self.api.states[RAGNAROK] = "offline"
        self.ctl.config["health"]["enabled"] = False

    def question(self):
        self.press("start", "ragnarok", roles=[PLAYER])
        return [button["custom_id"] for button in self.discord.last()["components"][0]["components"]]

    def test_somebody_with_the_right_agrees(self):
        yes, _ = self.question()
        self.press(yes, user=BEN, roles=[PLAYER])
        self.assertEqual((self.discord.last()["content"], self.signals()), ("You may not answer this.", []))
        self.press(yes, user=ANNA, roles=[PLAYER])
        self.assertEqual(self.signals(), [])  # never agree with yourself
        self.press(yes, user=BEN, roles=[CREW])
        self.assertEqual(self.signals(), [("start", RAGNAROK)])
        self.press(yes, user=BEN, roles=[CREW])
        self.assertIn("is over", self.discord.last()["content"])
        self.assertEqual(len(self.signals()), 1)

    def test_refuse_withdraw_and_expire(self):
        _, no = self.question()
        self.press(no, user=ANNA)
        self.assertIn("not now", self.discord.last()["content"])
        yes, _ = self.question()
        self.press("start", "ragnarok", roles=[PLAYER])
        self.assertIn("already a question", self.discord.last()["content"])
        self.now += 1801
        self.press(yes, user=BEN, roles=[CREW])
        self.assertIn("is over", self.discord.last()["content"])
        self.press("ark:yes:made-up", user=BEN, roles=[CREW])
        self.assertIn("is over", self.discord.last()["content"])
        self.assertEqual(self.signals(), [])

    def test_a_running_map_needs_no_question(self):
        self.see("ragnarok", panel_state="running")
        self.press("start", "ragnarok", roles=[PLAYER])
        self.assertIn("already running", self.discord.last()["content"])


class SettingsTests(BotCase):
    def test_validation(self):
        self.assertEqual(bot_settings({}), {"enabled": False, "guild": None, "roles": {}})
        bot_settings({"discord_bot": {"roles": {"stop": {CREW: ["a-map-that-was-removed"]}}}})
        for wrong in ([], {"x": 1}, {"enabled": 1}, {"guild": 100000000000000000}, {"roles": {"restore": {}}}, {"roles": {"stop": {"Crew": "all"}}},
                      {"roles": {"stop": {CREW: []}}}, {"roles": {"stop": {CREW: "island"}}}, {"roles": {"stop": []}}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                bot_settings({"discord_bot": wrong})

    def test_tables_in_the_dashboard(self):
        view = self.bot.view()
        self.assertEqual([role["name"] for role in view["roles"]], ["Crew", "Player", "@everyone"])
        self.assertNotIn("SECRET", json.dumps(view))
        self.bot.allow("stop", PLAYER, ["ragnarok"])
        self.assertEqual(self.bot.settings()["roles"]["stop"], {CREW: ["island"], PLAYER: ["ragnarok"]})
        self.bot.allow("stop", CREW, [])
        self.assertEqual(self.bot.settings()["roles"]["stop"], {PLAYER: ["ragnarok"]})
        for wrong in (("restore", CREW, "all"), ("stop", OTHER, "all"), ("stop", CREW, ["nowhere"]), ("stop", CREW, None), ("stop", None, "all")):
            with self.assertRaises(ValueError):
                self.bot.allow(*wrong)
        with self.assertRaises(ValueError):
            self.bot.choose(OTHER)
        self.bot.choose(GUILD)
        self.assertTrue(self.bot.settings()["roles"])
        self.key.unlink()
        with self.assertRaisesRegex(ValueError, "token"):
            self.bot.turn(True)
        self.assertEqual(self.bot.check_row()[0], "FAIL")

    def test_commands_and_rate_limit(self):
        self.discord.fail = {"/commands": [429]}
        self.bot.commands(GUILD, self.bot.described(self.bot.maps()))
        method, path, body, header = self.discord.calls[-1]
        self.assertEqual((method, path, header), ("PUT", f"/applications/900/guilds/{GUILD}/commands", "Bot " + TOKEN))
        self.assertEqual([option["name"] for option in body[0]["options"]], ["status", "join", "players", "start", "stop", "restart", "save", "day"])
        self.assertEqual(body[0]["options"][3]["options"][0]["choices"], [{"name": "The Island", "value": "island"}, {"name": "Ragnarok", "value": "ragnarok"}])


class Gateway:
    """A small WebSocket server that plays one session."""

    def __init__(self, play):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.play, self.got = play, []
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def connect(self, host, port):
        return socket.create_connection(self.server.getsockname(), timeout=10)

    def run(self):
        self.sock, _ = self.server.accept()
        self.file = self.sock.makefile("rb")
        key = [line.split(b": ")[1].strip() for line in iter(self.file.readline, b"\r\n") if line.lower().startswith(b"sec-websocket-key")][0]
        proof = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        self.sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n")
        try:
            self.play(self)
        finally:
            self.file.close()
            self.sock.close()

    def send(self, data, kind=1, final=True):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        size = len(raw)
        head = bytes([(0x80 if final else 0) | kind]) + (bytes([size]) if size < 126 else struct.pack("!BH", 126, size) if size < 65536 else struct.pack("!BQ", 127, size))
        self.sock.sendall(head + raw)

    def read(self):
        first, second = self.file.read(2)
        assert second & 0x80  # a client always masks
        size = second & 0x7F
        size = struct.unpack("!H", self.file.read(2))[0] if size == 126 else struct.unpack("!Q", self.file.read(8))[0] if size == 127 else size
        mask, raw = self.file.read(4), self.file.read(size)
        return first & 0x0F, bytes(byte ^ mask[i % 4] for i, byte in enumerate(raw))

    def close(self):
        self.thread.join(5)
        self.server.close()


class ConnectionTests(BotCase):
    def gateway(self, play):
        gateway = Gateway(play)
        self.addCleanup(gateway.close)
        return gateway

    def test_frames(self):
        def play(server):
            server.send(b'{"a":', final=False)
            server.send(b"hi", kind=9)
            server.send(b"1}", kind=0)
            server.got.append(server.read())
            server.send({"long": "x" * 70000})
            server.got.append(server.read())
            server.read()  # the client looked and found nothing more
            server.send(struct.pack("!H", 4004), kind=8)
        server = self.gateway(play)
        client = WebSocket(("host", 1, "/"), connect=server.connect)
        self.assertEqual(client.receive(5), {"a": 1})
        client.send({"y": "é" * 300})
        self.assertEqual(len(client.receive(5)["long"]), 70000)
        self.assertIsNone(client.receive(0))
        client.send({})
        with self.assertRaises(Closed) as caught:
            client.receive(5)
        self.assertEqual(caught.exception.code, 4004)
        client.close()
        self.assertEqual(server.got[0], (10, b"hi"))
        self.assertEqual(json.loads(server.got[1][1]), {"y": "é" * 300})

    def test_wrong_answers_end_the_connection(self):
        for play in (lambda server: server.sock.sendall(b"\x81\xff" + b"x" * 20), lambda server: server.sock.sendall(b"\x81\x7f" + b"\xff" * 8), lambda server: None):
            client = WebSocket(("host", 1, "/"), connect=self.gateway(play).connect)
            with self.assertRaises(Closed):
                client.receive(5)
            client.close()

    def test_session(self):
        done = threading.Event()

        def play(server):
            server.send({"op": 10, "d": {"heartbeat_interval": 1000}})
            server.got.append(json.loads(server.read()[1]))
            server.send({"op": 0, "s": 1, "t": "READY", "d": {"application": {"id": "901"}, "user": {"username": "arkbot"}}})
            server.send({"op": 0, "s": 2, "t": "INTERACTION_CREATE", "d": {"id": "7", "token": "ONCE", "type": 2, "guild_id": GUILD, "member": {"user": {"id": ANNA, "username": "anna"}, "roles": []},
                                                                           "data": {"options": [{"name": "status"}]}}})
            for _ in range(2):
                server.got.append(json.loads(server.read()[1]))
                server.send({"op": 11})
            done.set()
            server.got.append(server.read())
        server = self.gateway(play)
        bot = Bot(self.ctl, self.monitor, self.key, self.bot.store, connect=server.connect, opener=self.discord.open)
        bot.start()
        self.assertTrue(done.wait(10))
        self.assertEqual(bot.check_row()[0], "OK")
        self.assertEqual(server.got[0]["d"]["intents"], 0)
        self.assertEqual(server.got[2], {"op": 1, "d": 2})
        self.assertTrue(any("/interactions/7/ONCE/callback" in call[1] for call in self.discord.calls))
        self.assertTrue(any(call[1] == f"/applications/901/guilds/{GUILD}/commands" for call in self.discord.calls))
        self.ctl.config["discord_bot"]["enabled"] = False
        end = time.time() + 10
        while len(server.got) < 4 and time.time() < end:
            time.sleep(.05)
        self.assertEqual(server.got[3][0], 8)
        self.assertEqual(self.discord.calls[-1][2], [])  # no commands are left behind
        bot.close()
        self.assertNotIn("SECRET", "".join(self.said))

    def test_a_normal_new_connection_is_silent(self):
        bot = Bot(self.ctl, self.monitor, self.key, clock=lambda: self.now)
        lengths, seen = [7200, 7200, 1, 1], []

        def session(token):
            seen.append(len(self.said))
            if not lengths:
                bot.stop_event.set()
                return
            if not bot.told:
                bot.told = True
                self.ctl.say("connected")
            self.now += lengths.pop(0)
            raise Closed()

        def wait(seconds):
            self.now += 1000
        bot.session, bot.wake.wait = session, wait
        bot.loop()
        self.assertEqual(seen[:3], [0, 1, 1])  # two long connections ended without a word
        self.assertEqual([line for line in self.said if "connecting again" in line], ["Discord bot: connection closed; connecting again."])

    def test_a_refused_token_is_explained(self):
        server = self.gateway(lambda server: (server.send({"op": 10, "d": {"heartbeat_interval": 1000}}), server.read(), server.send(struct.pack("!H", 4004), kind=8)))
        bot = Bot(self.ctl, self.monitor, self.key, connect=server.connect, opener=self.discord.open)
        bot.start()
        end = time.time() + 10
        while not bot.error and time.time() < end:
            time.sleep(.05)
        bot.close()
        self.assertIn("does not accept the token", bot.error)
        bot.thread.join(5)
        self.assertIn("does not accept the token", "".join(self.said))


if __name__ == "__main__":
    unittest.main()
