import copy
import io
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace

import paths
from ark_inventory import Inventory, classify, cluster_findings, startup_facts
from ark_journal import Journal
from test_controller import CONFIG, FakeApi, module

START = ('./ShooterGameServer {map}?listen?SessionName="My ARK"?ServerPassword=SECRETjoin?ServerAdminPassword=SECRETadmin'
         '?Port={port}?RCONPort={rcon}?QueryPort={query}?RCONEnabled=True -server -clusterid={cluster} -ClusterDirOverride=/ark-cluster -log')
ISLAND, RAGNAROK, NEW = "01234567", "89abcdef", "aaaaaaaa"


def server(sid, *, map="TheIsland", port=7777, rcon=27020, query=27015, cluster="SECRETcluster", command=START, **extra):
    facts = startup_facts(command.format(map=map, port=port, rcon=rcon, query=query, cluster=cluster) if command else command)
    return {"identifier": sid, "uuid": sid + "-full", "name": f"ARK {sid[:2]}", "node": "node1", "ip": "10.0.0.5", "port": port,
            "memory": 12288, "addresses": ["203.0.113.9", "10.0.0.5"], "facts": facts, **extra}


def two(**ragnarok):
    return [server(ISLAND), server(RAGNAROK, **{"map": "Ragnarok", "port": 7787, "rcon": 27021, "query": 27016, **ragnarok})]


class FactsTests(unittest.TestCase):
    def test_start_command(self):
        facts = server(ISLAND)["facts"]
        self.assertEqual(facts, {"kind": "ase", "map": "TheIsland", "cluster": "SECRETcluster", "folder": "/ark-cluster",
                                 "port": 7777, "query_port": 27015, "rcon_port": 27020})

    def test_masked_missing_and_other_commands_are_not_guessed(self):
        masked = startup_facts("./ShooterGameServer [hidden]?listen?ServerAdminPassword=[hidden]?Port=7777?QueryPort=[hidden] [hidden]")
        self.assertEqual(masked, {"kind": "ase", "map": None, "cluster": None, "folder": None, "port": 7777, "query_port": None, "rcon_port": None})
        self.assertEqual(startup_facts("./ShooterGameServer TheIsland?listen")["cluster"], "")  # readable, so really not set
        self.assertEqual(startup_facts("./ArkAscendedServer.exe TheIsland_WP")["kind"], "asa")
        for command in (None, "", 5, "java -jar server.jar", "./start.sh"):
            facts = startup_facts(command)
            self.assertEqual((facts["kind"], facts["cluster"], facts["port"]), ("unknown", None, None))
        self.assertIsNone(startup_facts("./ShooterGameServer X?Port=$PORT -clusterid=${ID}")["port"])

    def test_api_client_keeps_no_start_command(self):
        with tempfile.TemporaryDirectory() as folder:
            key = pathlib.Path(folder) / "api.key"
            key.write_text("k")
            api = module.ApiClient("https://panel.example.com", key)
            item = {"attributes": {"identifier": ISLAND, "uuid": "u", "name": "ARK", "node": "n", "limits": {"memory": 0}, "is_suspended": True,
                                   "invocation": START.format(map="Ragnarok", port=1, rcon=2, query=3, cluster="c"),
                                   "relationships": {"allocations": {"data": [{"attributes": {"ip": "10.0.0.1", "port": 1, "is_default": False}},
                                                                              {"attributes": {"ip": "10.0.0.2", "port": 7777, "is_default": True}}]}}}}
            api.opener = SimpleNamespace(open=lambda *_, **__: io.BytesIO(json.dumps({"data": [item]}).encode()))
            found, = api.servers()
        self.assertNotIn("SECRET", json.dumps(found))
        self.assertEqual((found["ip"], found["port"], found["memory"], found["suspended"], found["facts"]["map"]), ("10.0.0.2", 7777, None, True, "Ragnarok"))


class FindingTests(unittest.TestCase):
    def codes(self, servers, **specs):
        config = copy.deepcopy(CONFIG)
        for alias, changes in specs.items():
            config["servers"][alias].update(changes)
        found = cluster_findings(config, servers)
        self.assertNotIn("SECRET", json.dumps(found))
        return {(x["level"], x["code"]) for x in found}

    def test_healthy_cluster(self):
        self.assertEqual(self.codes(two()), {("OK", "cluster-id"), ("SKIP", "cluster-storage")})

    def test_cluster_id(self):
        self.assertIn(("FAIL", "cluster-id"), self.codes(two(cluster="other")))
        self.assertIn(("FAIL", "cluster-id"), self.codes(two(command="./ShooterGameServer Ragnarok?listen")))
        masked = self.codes(two(command="./ShooterGameServer [hidden]?Port={port}"))
        self.assertIn(("SKIP", "cluster-unknown"), masked)
        self.assertNotIn("cluster-id", {code for _, code in masked})
        plain = "./ShooterGameServer {map}?Port={port}"
        self.assertIn(("WARN", "cluster-id"), self.codes([server(ISLAND, command=plain), server(RAGNAROK, command=plain, port=7787)]))

    def test_ports(self):
        self.assertIn(("FAIL", "port-conflict"), self.codes(two(port=7778)))  # raw socket of the first map
        self.assertIn(("FAIL", "port-conflict"), self.codes(two(query=27015)))
        self.assertNotIn(("FAIL", "port-conflict"), self.codes(two(port=7778, node="node2")))
        self.assertIn(("FAIL", "port-overlap"), self.codes(two(query=7788)))
        same = {"rcon_host": "10.0.0.5", "rcon_port": 27020}
        found = self.codes(two(), island=same, ragnarok=same)
        self.assertLessEqual({("FAIL", "rcon-duplicate"), ("WARN", "rcon-drift")}, found)
        self.assertNotIn(("FAIL", "rcon-duplicate"), self.codes(two(), island=same, ragnarok={**same, "enabled": False}))

    def test_missing_unsupported_and_world(self):
        self.assertEqual(self.codes([server(ISLAND)]), {("FAIL", "missing")})
        self.assertIn(("FAIL", "kind"), self.codes(two(command="ArkAscendedServer.exe")))
        self.assertIn(("WARN", "suspended"), self.codes(two(suspended=True)))
        file = {"save_verification": {"enabled": True, "method": "pterodactyl", "file": "ShooterGame/Saved/SavedArks/TheIsland.ark"}}
        self.assertIn(("WARN", "world"), self.codes(two(), ragnarok=file))
        self.assertNotIn(("WARN", "world"), self.codes(two(), island=file))


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.said, self.events = [], []
        self.api = FakeApi()
        self.api.servers = lambda: self.servers
        self.servers = [*two(), server(NEW, port=7797, rcon=27022, query=27017), server("bbbbbbbb", command="java"), server("cccccccc", command=None, uuid="own")]
        self.restart()

    def restart(self):
        journal = Journal(self.root / "db", say=self.said.append)
        self.addCleanup(journal.close)
        self.ctl = module.Controller(copy.deepcopy(CONFIG), self.api, rcon=self.api, log=self.said.append, journal=journal)
        self.ctl.event_sink = self.events.append
        self.inventory = Inventory(self.ctl, own="own")

    def kinds(self):
        found = [event["kind"] for event in self.events]
        self.events.clear()
        return found

    def test_states(self):
        self.ctl.config["servers"]["ragnarok"]["enabled"] = False
        self.ctl.config["servers"]["gone"] = {"id": "dddddddd"}
        rows = {row["id"]: row["state"] for row in classify(self.ctl.config, self.servers, "own")}
        self.assertEqual(rows, {ISLAND: "managed", RAGNAROK: "disabled", NEW: "new", "bbbbbbbb": "other", "dddddddd": "missing"})

    def test_new_server_is_reported_once_ever_and_never_touched(self):
        self.inventory.scan()
        self.assertEqual(self.kinds(), ["map_discovered"])
        self.inventory.scan()
        self.restart()
        self.inventory.scan()
        self.assertEqual(self.kinds(), [])
        self.assertEqual(self.api.events, [])
        self.assertEqual(set(self.ctl.servers), {"island", "ragnarok"})
        self.assertNotIn("SECRET", "\n".join(self.said))

    def test_missing_needs_two_complete_answers(self):
        self.inventory.scan()
        self.kinds()
        everything, self.servers = self.servers, [self.servers[0]]
        self.inventory.scan()
        self.assertEqual(self.kinds(), [])
        def broken():
            raise RuntimeError("API HTTP 502")
        self.api.servers = broken
        self.inventory.scan()
        self.inventory.scan()
        self.assertEqual(self.kinds(), [])
        self.assertTrue(self.inventory.view()["failing"])
        self.api.servers = lambda: self.servers
        self.inventory.scan()
        self.inventory.scan()
        self.assertEqual(self.kinds(), ["map_missing"])
        self.servers = everything
        self.inventory.scan()
        self.assertEqual(self.kinds(), ["map_found"])

    def test_problem_is_reported_once_and_recovery_too(self):
        good = self.servers
        self.servers = two(cluster="other")
        self.inventory.scan()
        self.inventory.scan()
        self.assertEqual(self.kinds(), ["cluster_problem"])
        self.servers = good[:2]
        self.inventory.scan()
        self.assertEqual(self.kinds(), ["cluster_recovered"])

    def test_import_is_explicit_and_disabled(self):
        path = self.root / "controller.json"
        raw = json.dumps(self.ctl.config).encode()
        path.write_bytes(raw)
        store = module.ConfigStore(path, self.ctl, raw)
        self.api.states[NEW] = "running"
        with self.assertRaises(ValueError):
            module.import_map(self.ctl, store, self.inventory, NEW, "center")  # no scan yet
        self.inventory.show()
        self.assertIn("NEW ARK server", "\n".join(self.said))
        for sid, name in (("bbbbbbbb", "x"), ("cccccccc", "x"), ("nothere1", "x"), (NEW, "island"), (NEW, "Bad Name"), (ISLAND, "again")):
            with self.subTest(sid=sid, name=name), self.assertRaises(ValueError):
                module.import_map(self.ctl, store, self.inventory, sid, name)
        module.import_map(self.ctl, store, self.inventory, NEW, "center")
        self.assertEqual(json.loads(path.read_text())["servers"]["center"], {
            "id": NEW, "save_command": "saveworld", "enabled": False,
            "rcon_host": "10.0.0.5", "rcon_port": 27022, "query_host": "10.0.0.5", "query_port": 27017})
        self.assertEqual(self.api.events, [])


if __name__ == "__main__":
    unittest.main()
