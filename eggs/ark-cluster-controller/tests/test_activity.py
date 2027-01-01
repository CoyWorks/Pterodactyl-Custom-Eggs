import copy
import json
import unittest

import paths  # noqa: F401
from ark_activity import Activity, title
from ark_backups import WORLDS
from ark_mods import Mods, fetch_details, mod_ids, startup_mods
from ark_settings import exclusive_join, expand_startup
from ark_web import event_text
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = "01234567", "89abcdef"
ROY, OTHER = "1234567890123456789", "76561198000000001"


class Api(FakeApi):
    def __init__(self):
        super().__init__()
        self.saves, self.online, self.chats, self.mods, self.uptime = {sid: set() for sid in self.states}, {}, [], {}, 60_000

    def list_files(self, sid, folder):
        assert folder == WORLDS
        return {"data": [{"attributes": {"name": name, "modified_at": "2026-12-31T10:00:00+00:00"}} for name in sorted(self.saves[sid])]}

    def list_players(self, name, spec, *, timeout):
        return self.online.get(name, b"No Players Connected")

    def chat_to(self, name, spec, player, message):
        self.chats.append((name, player, message))

    def resources(self, sid, *, timeout):
        return {"current_state": self.states[sid], "resources": {"uptime": self.uptime}}

    def servers(self):
        return [{"identifier": sid, "mods": self.mods.get(sid, [])} for sid in self.states]


class ActivityCase(unittest.TestCase):
    def setUp(self):
        self.time = 0
        config = copy.deepcopy(CONFIG)
        config["health"] = {"enabled": True, "poll_interval_seconds": 30, "max_backoff_seconds": 60}
        config["players"] = {"enabled": True, "track": True, "join_hint": True}
        for number, spec in enumerate(config["servers"].values()):
            spec.update(rcon_host="172.18.0.1", rcon_port=27020 + number)
        self.api, self.said, self.events = Api(), [], []
        self.ctl = module.Controller(config, self.api, rcon=self.api, clock=lambda: self.time, wall=lambda: 1_700_000_000 + self.time,
                                     sleep=lambda _: None, log=self.said.append)
        self.ctl.event_sink = self.events.append
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.time, wall=lambda: 1_700_000_000 + self.time, event=lambda _: None)
        self.activity = Activity(self.ctl, self.monitor)

    def run_for(self, seconds):
        for _ in range(0, seconds, 30):
            self.time += 30
            self.monitor.poll_once()

    def join(self, alias, *players):
        self.api.online = {alias: "\n".join(f"{number}. {name}, {player}" for number, (name, player) in enumerate(players)).encode()}


class ActivityTests(ActivityCase):
    def test_hint_only_for_a_forgotten_survivor(self):
        self.api.saves[RAGNAROK] = {f"{ROY}.arkprofile", f"{OTHER}.profilebak", f"{OTHER}.arktributetribe"}
        self.join("island", ("Roy", ROY), ("Other, B", OTHER))
        self.run_for(600)
        self.assertEqual([(name, player) for name, player, _ in self.api.chats], [("island", ROY)])
        self.assertIn("survivor on Ragnarok", self.api.chats[0][2])
        module.announcement_text(self.api.chats[0][2])
        self.api.online = {}
        self.run_for(600)
        self.join("island", ("Roy", ROY))
        self.run_for(300)
        self.assertEqual(len(self.api.chats), 1)  # at most once a day
        self.assertNotIn(ROY, json.dumps(self.events))

    def test_no_hint_with_a_survivor_here_or_nowhere(self):
        self.api.saves = {ISLAND: {f"{ROY}.arkprofile"}, RAGNAROK: {f"{ROY}.arkprofile"}}
        self.join("island", ("Roy", ROY), ("Other", OTHER))
        self.run_for(300)
        self.assertEqual(self.api.chats, [])

    def test_failure_is_quiet(self):
        self.api.list_files = lambda *_: (_ for _ in ()).throw(RuntimeError("API HTTP 403: files/list"))
        self.join("island", ("Roy", ROY))
        self.run_for(300)
        self.assertEqual(self.api.chats, [])
        self.assertEqual(self.monitor.records["island"]["players"], 1)
        self.assertEqual(self.activity.survivors(), {"unread": ["island", "ragnarok"], "players": []})

    def test_time_and_last_map(self):
        self.join("island", ("Roy", ROY))
        self.run_for(1800)
        self.join("ragnarok", ("Roy", ROY))
        self.run_for(600)
        seen, = self.activity.view()["seen"]
        self.assertEqual((seen["map"], seen["online"], seen["name"]), ("ragnarok", True, "Roy"))
        self.assertTrue(2100 <= seen["seconds"] <= 2400, seen["seconds"])
        self.api.online = {}
        self.run_for(600)
        self.assertFalse(self.activity.view()["seen"][0]["online"])
        self.time += 91 * 86400
        self.join("island", ("Other", OTHER))
        self.run_for(120)
        self.assertEqual([item["id"] for item in self.activity.view()["seen"]], [OTHER])
        self.activity.forget()
        self.assertEqual(self.activity.view()["seen"], [])

    def test_nothing_is_kept_when_off(self):
        self.ctl.config["players"] = {"enabled": True}
        self.api.saves[RAGNAROK] = {f"{ROY}.arkprofile"}
        self.join("island", ("Roy", ROY))
        self.run_for(300)
        self.assertEqual((self.ctl.journal.visits(), self.api.chats), ([], []))

    def test_survivors_on_several_maps_come_first(self):
        self.api.saves = {ISLAND: {f"{ROY}.arkprofile", f"{OTHER}.arkprofile"}, RAGNAROK: {f"{ROY}.arkprofile"}}
        found = self.activity.survivors()["players"]
        self.assertEqual([(item["id"], [entry["map"] for entry in item["maps"]]) for item in found], [(ROY, ["island", "ragnarok"]), (OTHER, ["island"])])

    def test_settings_and_message(self):
        for wrong in ({"track": True}, {"enabled": True, "join_hint": True}, {"enabled": True, "track": 1}):
            with self.assertRaises(ValueError):
                module.player_settings({"players": wrong})
        self.assertEqual(title('rag_"narok'), "Rag  Narok")
        sent = []
        client = module.RconClient.__new__(module.RconClient)
        client._request = lambda name, spec, command, **_: sent.append(command)
        client.chat_to("island", {}, ROY, "Hello")
        self.assertEqual(sent, [f'ServerChatTo "{ROY}" Hello'.encode()])
        for player, text in (('1" x', "Hello"), (ROY, "a\nDoExit"), (ROY, "a | DoExit")):
            with self.assertRaises(ValueError):
                client.chat_to("island", {}, player, text)


class ModTests(ActivityCase):
    def setUp(self):
        super().setUp()
        self.api.states = {ISLAND: "running", RAGNAROK: "offline"}
        self.files = {"island": "731604991,859750100", "ragnarok": "859750100,731604991"}
        self.updates, self.asked = {"731604991": 100, "859750100": 100}, []
        reader = type("Reader", (), {"read": lambda _, refresh=False: {"maps": list(self.files), "rows": [
            {"name": "ActiveMods", "cells": {alias: {"value": value, "source": "file"} for alias, value in self.files.items()}}]}})()
        self.mods = Mods(self.ctl, reader, self.monitor, fetch=self.fetch)
        self.run_for(30)

    def fetch(self, ids):
        self.asked.append(ids)
        return {number: {"title": f"Mod {number}", "updated": self.updates.get(number), "gone": number not in self.updates} for number in ids}

    def test_differences_and_order(self):
        view = self.mods.view()
        self.assertTrue(view["order_differs"])
        self.assertEqual([row["missing"] for row in view["rows"]], [[], []])
        self.files["ragnarok"] = "731604991,111111"
        view = self.mods.view()
        self.assertFalse(view["order_differs"])
        self.assertEqual({row["id"]: (row["missing"], row["gone"]) for row in view["rows"]},
                         {"731604991": ([], False), "859750100": (["ragnarok"], False), "111111": (["island"], True)})
        self.api.mods = {RAGNAROK: ["731604991"]}  # the start command wins
        del self.files["island"]
        view = self.mods.view()
        self.assertEqual((view["unread"], [row["id"] for row in view["rows"]]), (["island"], ["731604991"]))

    def test_mods_in_a_startup_variable(self):
        def variable(name, value, default=""):
            return {"attributes": {"env_variable": name, "server_value": value, "default_value": default}}
        item = {"invocation": "cd x && ./ShooterGameServer \"${SERVER_MAP}?SessionName=${SESSION_NAME}?ServerAdminPassword=${ARK_ADMIN_PASSWORD}"
                              "?MaxPlayers={{MAX_PLAYERS}}?GameModIds=${MOD_ID}\" ${ARGS} & ARK_PID=$!; wait $ARK_PID",
                "relationships": {"variables": {"attributes": None}}}
        self.assertEqual(startup_mods(expand_startup(item)), ([], True))
        item["relationships"]["variables"] = {"data": [variable("MOD_ID", "731604991, 859750100"), variable("SERVER_MAP", None, "Ragnarok"), variable("MAX_PLAYERS", "12"),
                                                       variable("SESSION_NAME", "My ARK"), variable("ARK_ADMIN_PASSWORD", "hunter2"), variable("ARGS", "-crossplay -exclusivejoin")]}
        command = expand_startup(item)
        self.assertEqual(startup_mods(command), (["731604991", "859750100"], False))
        self.assertIn('"Ragnarok?SessionName=${SESSION_NAME}?', command)
        self.assertIn("?MaxPlayers=12?", command)
        self.assertNotIn("hunter2", command + expand_startup(item, spaces=True))
        self.assertTrue(exclusive_join(expand_startup(item, spaces=True)))
        item["relationships"]["variables"] = {"data": [variable("MOD_ID", "")]}
        self.assertEqual(startup_mods(expand_startup(item)), ([], False))
        servers = self.api.servers
        self.api.servers = lambda: [{**row, "mods_hidden": True} for row in servers()]
        view = self.mods.view()
        self.assertEqual((view["hidden"], view["unread"], view["rows"]), (["island", "ragnarok"], [], []))
        self.mods.show()

    def test_update_is_told_once_and_only_for_running_maps(self):
        self.updates["731604991"] = int(self.ctl.wall())
        for _ in range(3):
            self.time += 3601
            self.monitor.poll_once()
            self.api.uptime = (self.time + 60) * 1000
            self.time += 30
            self.monitor.poll_once()
            self.mods.tell(self.mods.view(refresh=True))
        self.assertEqual([(event["kind"], event["maps"]) for event in self.events], [("mod_updated", ["island"])])

    def test_installed_files_are_better_evidence_than_the_start(self):
        listing = lambda sid, folder, **_: {"data": [{"attributes": {"name": name, "modified_at": at}} for name, at in (
            ("731604991.mod", "1970-01-01T00:00:50+00:00"), ("731604991", "2027-01-01T00:00:00+00:00"), ("TheCenter", "2027-01-01T00:00:00+00:00"))]}
        self.api.list_files = listing
        rows = {row["id"]: row for row in self.mods.view()["rows"]}
        self.assertEqual((rows["731604991"]["outdated"], rows["731604991"]["absent"]), (["island"], []))
        self.assertEqual((rows["859750100"]["outdated"], rows["859750100"]["absent"]), ([], ["island", "ragnarok"]))
        self.mods.show()

    def test_steam_does_not_answer(self):
        self.mods.fetch = lambda ids: (_ for _ in ()).throw(TimeoutError())
        view = self.mods.view()
        self.assertIn("Steam did not answer", view["error"])
        self.assertEqual(len(view["rows"]), 2)
        self.mods.show()

    def test_answer_of_steam(self):
        answer = {"response": {"publishedfiledetails": [
            {"publishedfileid": "731604991", "result": 1, "title": "Structures\nPlus \u202e(S+)", "time_updated": 1680660170, "consumer_app_id": 346110},
            {"publishedfileid": "859750100", "result": 9}, {"publishedfileid": "5", "result": 1, "title": "x", "time_updated": 1, "consumer_app_id": 440}]}}
        import io
        sent = []
        opener = type("Opener", (), {"open": lambda _, request, timeout: sent.append(request.data) or io.BytesIO(json.dumps(answer).encode())})()
        found = fetch_details(["731604991", "859750100", "5"], opener=opener)
        self.assertEqual(found["731604991"], {"title": "StructuresPlus (S+)", "updated": 1680660170, "gone": False})
        self.assertEqual([found["859750100"]["gone"], found["5"]["gone"]], [True, True])
        self.assertIn(b"itemcount=3", sent[0])
        self.assertEqual(mod_ids("731604991, 859750100,731604991,x"), ["731604991", "859750100"])

    def test_events_have_texts(self):
        for kind in ("mod_updated", "join_hint_sent"):
            self.assertIsNotNone(event_text({"kind": kind}))


if __name__ == "__main__":
    unittest.main()
