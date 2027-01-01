import copy
import json
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.request

import paths  # noqa: F401
from ark_join import JoinPage, load_join, start_join
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = list(CONFIG["servers"])[:2]
VALID = {"enabled": True, "maps": {ISLAND: "203.0.113.10:27015", RAGNAROK: "play.example.org:27017"}}


class JoinTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        (self.root / "config").mkdir()
        self.time, self.said = 0, []
        config = copy.deepcopy(CONFIG)
        config["health"] = {"enabled": True}
        for spec in config["servers"].values():
            spec.update(rcon_host="172.18.0.1", rcon_port=27020)
        self.ctl = module.Controller(config, FakeApi(), clock=lambda: self.time, sleep=lambda _: None, log=self.said.append)
        self.monitor = module.HealthMonitor(self.ctl, clock=lambda: self.time, event=lambda _: None)

    def write(self, **changes):
        (self.root / "config/join.json").write_text(json.dumps({**VALID, **changes}))

    def record(self, alias, status, **more):
        self.monitor.records[alias] = {"spec": self.ctl.config["servers"][alias], "status": status, "sample_time": self.time, **more}

    def page(self, **changes):
        self.write(**changes)
        return JoinPage(self.ctl, self.monitor, load_join(self.root))

    def test_off_unless_enabled(self):
        self.assertIsNone(load_join(self.root))
        self.write(enabled=False)
        self.assertIsNone(start_join(self.ctl, self.monitor, self.root))
        self.assertEqual(self.said, [])

    def test_refuses_wrong_configuration(self):
        for change in ({"maps": {}}, {"maps": {ISLAND: "203.0.113.10"}}, {"maps": {ISLAND: "a b:1"}}, {"maps": {ISLAND: 'x"><script>:1'}},
                       {"maps": {ISLAND: "203.0.113.10:70000"}}, {"title": ""}, {"extra": 1}, {"url": "http://play.example.com"}, {"url": 'https://x"><script>'}, {"url": 1}, {"allowed_clients": ["8.8.8.8"]}, {"bind": "8.8.8.8"}):
            with self.subTest(change):
                self.write(**change)
                with self.assertRaises(ValueError):
                    load_join(self.root)
        (self.root / "config/join.json").write_text("{")
        self.assertIsNone(start_join(self.ctl, self.monitor, self.root))
        self.assertIn("not valid JSON", self.said[-1])

    def test_shows_state_and_a_link_only_where_joining_is_possible(self):
        self.record(ISLAND, "ready", players=1)
        self.record(RAGNAROK, "offline", players=4)
        text = self.page(title="Roy & <friends>").render().decode()
        self.assertIn("Roy &amp; &lt;friends&gt;", text)
        self.assertIn("Online · 1 player<", text)
        self.assertIn("steam://connect/203.0.113.10:27015", text)
        self.assertNotIn("steam://connect/play.example.org", text)
        self.assertNotIn("4 player", text)

    def test_copy_button_and_names_without_join_button(self):
        """Steam does not accept names in connect links any more."""
        for alias in (ISLAND, RAGNAROK):
            self.record(alias, "ready")
        text = self.page().render().decode()
        self.assertEqual(text.count("steam://connect/"), 1)
        self.assertIn('data-address="play.example.org:27017"', text)
        self.assertEqual(text.count("steam://open/servers"), 1)

    def test_private_fields_never_reach_the_page(self):
        self.record(ISLAND, "ready", players=2, reason="PRIVATE", names=["PRIVATE"], metrics={"uptime": 424242}, last_api_success="PRIVATE")
        text = self.page().render().decode()
        for secret in ("PRIVATE", "424242", "172.18.0.1", "27020", self.ctl.config["panel_url"], *(spec["id"] for spec in self.ctl.servers.values())):
            self.assertNotIn(secret, text)

    def test_old_information_and_disabled_maps(self):
        self.record(ISLAND, "ready", players=2)
        self.time = 1000
        self.ctl.config["servers"][RAGNAROK]["enabled"] = False
        text = self.page().render().decode()
        self.assertIn("Status unknown", text)
        self.assertNotIn("play.example.org", text)

    def test_visitors_get_a_cached_page(self):
        page, built = self.page(), []
        page.render = lambda: built.append(1) or b"x"
        for self.time in (0, 5, 14, 15):
            page.page()
        self.assertEqual(len(built), 2)

    def test_serves_only_the_page(self):
        self.record(ISLAND, "ready")
        page = self.page()
        page.settings["port"] = 0
        page.start()
        self.addCleanup(page.close)
        base = f"http://127.0.0.1:{page.httpd.server_address[1]}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + "/", timeout=5) as answer:
            self.assertIn("default-src 'none'", answer.headers["Content-Security-Policy"])
            self.assertNotIn("Python", answer.headers["Server"])
        with opener.open(base + "/join.js", timeout=5) as answer:
            self.assertIn("javascript", answer.headers["Content-Type"])
        for path, data, code in (("/api/state", None, 404), ("/api/action", b"{}", 501), ("/?x=1", None, 404), ("/app.js", None, 404)):
            with self.subTest(path), self.assertRaises(urllib.error.HTTPError) as caught:
                opener.open(base + path, data=data, timeout=5)
            self.assertEqual(caught.exception.code, code)
            caught.exception.close()


if __name__ == "__main__":
    unittest.main()
