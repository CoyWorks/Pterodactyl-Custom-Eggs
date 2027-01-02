import base64
import http.client
import ipaddress
import json
import pathlib
import tempfile
import unittest

import paths  # noqa: F401
import test_web
from ark_access import Access, Person, acting, actor
from ark_controller import atomic_write
from ark_web import WebConsole


def basic(name, password):
    return "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()


class AccessTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "webui-users.key"
        self.said = []
        self.access = self.open()

    def open(self):
        return Access(self.path, lambda: basic("admin", "owner"), self.said.append, atomic_write)

    def test_passwords_are_made_here_and_never_stored(self):
        password = self.access.add("anna", "operator", ["island"], ["island", "ragnarok"])
        self.assertRegex(password, r"^([a-z2-9]{5}-){3}[a-z2-9]{5}$")
        self.assertNotIn(password, self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        person = self.open().identify(basic("anna", password))  # also after a restart
        self.assertEqual((person.name, person.role, person.maps), ("anna", "operator", ["island"]))
        for header in (basic("anna", "wrong"), basic("bob", password), basic("anna", ""), "Basic ???", "Bearer x", "", basic("admin", password), "Basic \xff"):
            with self.subTest(header):
                self.assertIsNone(self.access.identify(header))
        self.assertTrue(self.access.identify(basic("admin", "owner")).admin)
        renewed = self.access.reset("anna")
        self.assertIsNone(self.access.identify(basic("anna", password)))
        self.access.update("anna", "viewer", "all", ["island"])
        self.assertEqual(self.access.identify(basic("anna", renewed)).role, "viewer")
        self.access.remove("anna")
        self.assertIsNone(self.access.identify(basic("anna", renewed)))

    def test_without_an_owner_key_nobody_gets_in(self):
        for owner in (None, ""):
            self.assertIsNone(Access(None, lambda: owner).identify(""))

    def test_refuses_wrong_input(self):
        self.access.add("anna", "viewer", "all", ["island"])
        for values in (("anna", "viewer", "all"), ("admin", "viewer", "all"), ("A", "viewer", "all"), ("x:y", "viewer", "all"), (5, "viewer", "all"),
                       ("bob", "king", "all"), ("bob", "viewer", []), ("bob", "viewer", ["nowhere"]), ("bob", "viewer", "island")):
            with self.subTest(values), self.assertRaises(ValueError):
                self.access.add(*values, ["island"])
        for name in ("bob", None, ["anna"]):
            with self.subTest(name), self.assertRaises(ValueError):
                self.access.remove(name)
        self.assertEqual([user["name"] for user in self.access.view()["users"]], ["anna"])

    def test_damaged_file_keeps_the_administrator_and_is_not_overwritten(self):
        for text in ("{", '{"anna": {}}', '{"admin": {"role": "admin"}}', "[]"):
            with self.subTest(text):
                self.path.write_text(text)
                access = self.open()
                self.assertTrue(access.identify(basic("admin", "owner")).admin)
                with self.assertRaises(ValueError):
                    access.add("bob", "viewer", "all", [])
                self.assertEqual(self.path.read_text(), text)

    def test_roles(self):
        viewer, operator, admin = Person("v", "viewer", "all"), Person("o", "operator", ["island"]), Person("a", "admin", "all")
        for person, method, path, allowed in (
                (viewer, "GET", "/", True), (viewer, "GET", "/api/state", True), (viewer, "GET", "/api/history?before=1", True), (viewer, "GET", "/api/status", False),
                (viewer, "POST", "/api/action", False), (viewer, "POST", "/api/state", False), (operator, "POST", "/api/action", True), (operator, "POST", "/api/broadcast", True),
                (operator, "GET", "/api/users", False), (operator, "POST", "/api/users/add", False), (operator, "POST", "/api/settings/save", False),
                (operator, "POST", "/api/backups/restore", False), (operator, "POST", "/api/mods/save", False), (operator, "POST", "/api/new", False), (admin, "POST", "/api/new", True)):
            with self.subTest(person=person.name, path=path, method=method):
                self.assertEqual(person.may(method, path), allowed)
        self.assertEqual([operator.sees(x) for x in (["island"], ["island", "ragnarok"], [], ["all"])], [True, False, False, False])

    def test_name_of_the_person_follows_the_work(self):
        with acting("anna"):
            with acting("bob"):
                self.assertEqual(actor(), "bob")
            self.assertEqual(actor(), "anna")
        self.assertIsNone(actor())


class RequestTests(test_web.WebTests):
    """The same checks over HTTP, where a hidden button is no protection."""

    def setUp(self):
        super().setUp()
        folder = pathlib.Path(self.tmp.name)
        settings = {"bind": "127.0.0.1", "port": 0, "host": "localhost", "origin": "http://localhost", "authorization": basic("admin", "owner"),
                    "clients": {ipaddress.IPv4Address("127.0.0.1")}, "users": folder / "webui-users.key"}
        self.emitted = []
        self.ctl.emit = lambda kind, **data: self.emitted.append((kind, actor()))
        self.web = WebConsole(self.ctl, self.web.monitor, folder / "guard", settings, clock=lambda: self.t)
        self.web.access.write = atomic_write
        known = ["island", "fjordur"]
        self.logins = {"admin": "owner", **{name: self.web.access.add(name, role, maps, known) for name, role, maps in
                                            (("vera", "viewer", ["island"]), ("otto", "operator", ["island"]), ("olga", "operator", "all"))}}
        self.web.start()
        self.addCleanup(self.web.close)

    def ask(self, name, path, data=None, csrf=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.web.httpd.server_address[1], timeout=5)
        self.addCleanup(connection.close)
        headers = {"Host": "localhost", "Authorization": basic(name, self.logins[name])}
        if data is not None:
            headers.update({"Origin": "http://localhost", "Content-Type": "application/json", "X-CSRF-Token": csrf or self.ask(name, "/api/state")[1]["csrf"]})
        connection.request("GET" if data is None else "POST", path, body=None if data is None else json.dumps(data), headers=headers)
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def test_viewer_and_operator_over_http(self):
        self.web.note("one", targets=["island"])
        self.web.note("two", targets=["fjordur"])
        self.web.cached_maps = []
        state = self.ask("vera", "/api/state")[1]
        self.assertEqual(state["me"], {"name": "vera", "role": "viewer", "everywhere": False})
        self.assertEqual([row["alias"] for row in state["maps"]], ["island"])
        self.assertEqual([event["message"] for event in state["events"]], ["one"])
        self.assertEqual(self.ask("vera", "/api/action", {"action": "start", "target": "island"})[0], 403)
        for path in ("/api/status", "/api/settings", "/api/users", "/api/backups", "/api/mods", "/api/players", "/api/schedules", "/api/profiles"):
            with self.subTest(path):
                self.assertEqual((self.ask("vera", path)[0], self.ask("otto", path)[0]), (403, 403))
        for target in ("fjordur", "all", None, ["island"]):
            with self.subTest(target):
                self.assertEqual(self.ask("otto", "/api/action", {"action": "start", "target": target})[0], 403)
        self.assertEqual(self.ask("otto", "/api/prepare", {"action": "stop", "target": "all"})[0], 403)
        self.assertEqual(self.ask("olga", "/api/prepare", {"action": "stop", "target": "all"})[0], 200)
        self.assertEqual(self.ask("otto", "/api/action", {"action": "start", "target": "island"})[0], 202)
        self.wait()
        self.assertEqual(self.calls, [("start", ["island"])])
        self.assertIn("Web console: start requested for island by otto", self.said)
        for name in ("vera", "otto", "olga"):  # not in the list of actions, also not for all maps
            for action in ("backup", "restore", "broadcast", "update", None):
                with self.subTest(name=name, action=action):
                    self.assertEqual(self.ask(name, "/api/action", {"action": action, "target": "island"})[0], 403)
        challenge = self.ask("olga", "/api/prepare", {"action": "stop", "target": "island"})[1]  # a confirmation belongs to one person
        self.assertEqual(self.ask("otto", "/api/action", {"action": "stop", "target": "island", "token": challenge["token"], "confirmation": challenge["phrase"]})[0], 409)
        challenge = self.ask("otto", "/api/prepare", {"action": "stop", "target": "island"})[1]
        for extra in ({"force": True}, {"delay": 60}):
            with self.subTest(extra):
                self.assertEqual(self.ask("otto", "/api/action", {"action": "stop", "target": "island", "token": challenge["token"], "confirmation": challenge["phrase"], **extra})[0], 403)
        self.assertEqual(self.calls, [("start", ["island"])])

    def test_tokens_removal_and_managing_users(self):
        token = self.ask("vera", "/api/state")[1]["csrf"]
        self.assertEqual(self.ask("otto", "/api/action", {"action": "start", "target": "island"}, csrf=token)[0], 403)
        self.assertEqual(self.ask("olga", "/api/users/add", {"name": "eve", "role": "admin", "maps": "all"})[0], 403)
        status, answer = self.ask("admin", "/api/users/add", {"name": "eve", "role": "admin", "maps": "all"})
        self.assertEqual(status, 200)
        self.logins["eve"] = answer["password"]
        self.assertEqual(self.ask("eve", "/api/users")[0], 200)
        self.assertEqual(self.ask("eve", "/api/users/remove", {"name": "otto"})[0], 200)
        self.assertEqual(self.ask("otto", "/api/state")[0], 401)
        self.assertEqual(self.ask("eve", "/api/users/remove", {"name": "admin"})[0], 409)
        self.assertIn(("users_changed", "eve"), self.emitted)
        self.assertNotIn(answer["password"], json.dumps(self.ask("admin", "/api/users")[1]) + " ".join(self.said))

    def test_countdown_of_another_map(self):
        self.web.scheduler = type("S", (), {"countdown": lambda _: {"action": "stop", "maps": ["fjordur"], "seconds": 50}, "cancel_manual": lambda _: True, "pending": {}, "failed": False})()
        self.assertIsNone(self.ask("otto", "/api/state")[1]["countdown"])
        self.assertEqual(self.ask("otto", "/api/countdown/cancel", {})[0], 403)
        self.assertEqual(self.ask("olga", "/api/countdown/cancel", {})[0], 200)

    def test_history_shows_only_own_maps(self):
        for number in range(120):
            self.ctl.journal.event({"kind": "save_verified", "map": "fjordur"})
        self.ctl.journal.event({"kind": "controller_started"})
        with acting("otto"):
            self.ctl.journal.event({"kind": "operation_completed", "action": "start", "maps": ["island"], "source": "web", "user": "otto"})
        page = self.ask("vera", "/api/history")[1]
        self.assertEqual([(event["targets"], event["user"]) for event in page["events"]], [(["island"], "otto")])
        self.assertIsNone(page["before"])


for inherited in [name for name in dir(test_web.WebTests) if name.startswith("test_")]:
    setattr(RequestTests, inherited, None)

if __name__ == "__main__":
    unittest.main()
