import copy
import datetime as dt
import gzip
import hashlib
import io
import json
import pathlib
import tarfile
import tempfile
import unittest
import unittest.mock
import uuid

import paths  # noqa: F401
from ark_backups import WORLDS, check_rows, doomed, ignored_files, switch
from ark_integrations import backup_settings
from ark_journal import Journal
from ark_web import WebConsole, event_text
from test_controller import CONFIG, FakeApi, module

ISLAND, RAGNAROK = "01234567", "89abcdef"
START = dt.datetime(2026, 12, 31, 12, 0).timestamp()
WORLD = {"TheIsland.ark": b"w" * 5000, "1.arkprofile": b"p", "2.arkprofile": b"q", "3.arktribe": b"t"}


def archive(files, folder=WORLDS, at=0):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name, content in files.items():
            item = tarfile.TarInfo(f"{folder}/{name}")
            item.size, item.mtime = len(content), at
            tar.addfile(item, io.BytesIO(content))
    return raw.getvalue()


class BackupPanel(FakeApi):
    """Pterodactyl's backups with real archives; restoring unpacks them over the files."""

    def __init__(self, case):
        super().__init__()
        self.case, self.stored, self.files = case, {sid: [] for sid in self.states}, {sid: dict(WORLD) for sid in self.states}
        self.age, self.cut_safety = 0, False
        self.refuse, self.slow, self.broken, self.statuses, self.deleted, self.restores = {}, set(), None, {}, [], []

    def error(self, name):
        if name in self.refuse:
            raise RuntimeError(f"API HTTP {self.refuse[name]}: {name}")

    def backups(self, sid):
        self.error("read")
        return [{key: value for key, value in item.items() if key != "raw"} for item in self.stored[sid]]

    def create_backup(self, sid, name, ignored):
        self.error("create")
        raw = archive(self.files[sid], at=self.case.now() - self.age)
        if self.cut_safety and "before restore" in name:
            raw, self.broken = raw, "cut"
        item = {"uuid": str(uuid.uuid4()), "name": name, "ignored_files": ignored.split("\n"), "is_successful": True, "is_locked": False,
                "checksum": "sha1:" + hashlib.sha1(raw).hexdigest(), "bytes": len(raw), "raw": raw, "created_at": self.stamp(), "completed_at": self.stamp()}
        if self.broken == "failed":
            item.update(is_successful=False)
        if self.broken == "cut":
            item["raw"] = raw[:-40]
        if self.broken == "changed":
            item["raw"] = archive({**self.files[sid], "TheIsland.ark": b"x" * 5000})
        if sid in self.slow:
            item.update(completed_at=None, is_successful=False)
        self.stored[sid].append(item)
        return item["uuid"]

    def stamp(self):
        return dt.datetime.fromtimestamp(self.case.now(), dt.timezone.utc).isoformat()

    def item(self, sid, number):
        return next(item for item in self.stored[sid] if item["uuid"] == number)

    def delete_backup(self, sid, number):
        self.error("delete")
        self.deleted.append(number)
        self.stored[sid].remove(self.item(sid, number))

    def lock_backup(self, sid, number):
        self.error("delete")
        item = self.item(sid, number)
        item["is_locked"] = not item["is_locked"]
        return item["is_locked"]

    def backup_url(self, sid, number):
        self.error("download")
        return f"https://node.example/download?token=SECRET&{sid}={number}"

    def restore_backup(self, sid, number):
        self.error("restore")
        assert self.states[sid] == "offline"
        self.restores.append(number)
        self.statuses[sid] = ["restoring_backup", "restoring_backup", None]
        with tarfile.open(fileobj=io.BytesIO(self.item(sid, number)["raw"])) as tar:
            for member in tar:
                self.files[sid][pathlib.PurePosixPath(member.name).name] = tar.extractfile(member).read()
        if self.broken == "half":
            self.files[sid]["TheIsland.ark"] = b"w"

    def server_status(self, sid):
        return self.statuses[sid].pop(0)

    def list_files(self, sid, folder):
        assert folder == WORLDS
        return {"data": [{"attributes": {"name": name, "size": len(content)}} for name, content in self.files[sid].items()]}

    def open(self, request, timeout):
        sid, _, number = request.full_url.rpartition("&")[2].partition("=")
        assert "Authorization" not in request.headers
        if self.broken == "unreachable":
            raise OSError("cannot reach token=SECRET")
        return io.BytesIO(self.item(sid, number)["raw"])


class BackupCase(unittest.TestCase):
    def setUp(self):
        self.time = 0
        self.config = copy.deepcopy(CONFIG)
        self.config["backup"] = {"enabled": True, "method": "panel"}
        self.api, self.said, self.events = BackupPanel(self), [], []
        self.api.states = dict.fromkeys(self.api.states, "offline")
        self.ctl = module.Controller(self.config, self.api, rcon=self.api, clock=lambda: self.time, wall=self.now, sleep=self.sleep, log=self.said.append)
        self.ctl.event_sink = self.events.append
        self.panel = self.ctl.backup.panel
        self.panel.open = self.api.open

    def now(self):
        return START + self.time

    def sleep(self, seconds):
        self.time += seconds

    def kinds(self):
        return [event["kind"] for event in self.events if event["kind"].startswith(("backup", "restore"))]

    def newest(self, alias="island"):
        return self.panel.rows(alias)[0]


class MakeTests(BackupCase):
    def test_backup_is_read_back(self):
        self.assertTrue(self.ctl.run("backup", ["island", "ragnarok"]))
        self.assertEqual(self.kinds(), ["backup_completed"])
        row = self.newest()
        self.assertEqual((row["kind"], row["status"], row["name"]), ("world", "ready", "ARK world 2026-12-31 12:00"))
        self.assertEqual({key: row["check"][key] for key in ("ok", "files", "profiles", "tribes")}, {"ok": True, "files": 4, "profiles": 2, "tribes": 1})
        self.assertNotIn("SECRET", "".join(self.said))

    def test_failures_are_reported(self):
        for broken, text in (("failed", "could not make the backup"), ("cut", "not usable"), ("changed", "checksum differs"), ("unreachable", "could not be downloaded")):
            with self.subTest(broken):
                self.events.clear()
                self.said.clear()
                self.api.broken = broken
                self.assertFalse(self.ctl.run("backup", ["island"]))
                self.assertIn("backup_failed", self.kinds())
                self.assertIn(text, "\n".join(self.said))
                self.assertNotIn("SECRET", "\n".join(self.said))
        self.assertEqual(self.newest()["check"], None)  # not reached is not the same as damaged
        self.api.broken = None
        self.api.slow.add(ISLAND)
        self.assertFalse(self.ctl.run("backup", ["island", "ragnarok"]))
        self.assertEqual([(event["kind"], event["maps"]) for event in self.events[-3:] if event["kind"].startswith("backup")],
                         [("backup_completed", ["ragnarok"]), ("backup_failed", ["island"])])

    def test_refusals_of_the_panel(self):
        for code, text in ((400, "backup limit"), (403, "no permission"), (429, "two backups per ten minutes")):
            self.api.refuse = {"create": code}
            self.assertFalse(self.ctl.run("backup", ["island"]))
            self.assertIn(text, "\n".join(self.said))

    def test_required_backup_blocks_a_stop(self):
        self.config["backup"]["policy"] = "required"
        self.api.states[ISLAND] = "running"
        self.api.broken = "failed"
        self.assertFalse(self.ctl.run("stop", ["island"]))
        self.assertNotIn(("stop", ISLAND), self.api.events)
        self.api.broken = None
        self.assertTrue(self.ctl.run("stop", ["island"]))

    def test_a_backup_must_hold_this_world_and_the_newest_save(self):
        self.config["servers"]["island"]["save_verification"] = {"file": WORLDS + "/Other.ark"}
        self.assertFalse(self.ctl.run("backup", ["island"]))
        self.assertIn("Other.ark, is not in it", "\n".join(self.said))
        del self.config["servers"]["island"]["save_verification"]
        self.api.states[ISLAND] = "running"
        self.api.age = 3600
        self.assertFalse(self.ctl.run("backup", ["island"]))
        self.assertIn("older than the save", "\n".join(self.said))
        self.api.age = 0
        self.assertTrue(self.ctl.run("backup", ["island"]))

    def test_settings(self):
        for wrong in ({"method": "cloud"}, {"verify": 1}, {"retain": {}}, {"method": "bridge", "retain": {"last": 1, "daily": 0, "weekly": 0}},
                      {"retain": {"last": 0, "daily": 1, "weekly": 1}}, {"retain": {"last": 1, "daily": -1, "weekly": 1}}, {"coordinated_restart": True}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                backup_settings({"backup": {"enabled": True, "method": "panel", **wrong}})

    def test_filter(self):
        lines = ignored_files(WORLDS).split("\n")
        self.assertEqual(lines[:3], ["*", f"!/{WORLDS}/*", f"/{WORLDS}/*/*"])


class RetentionTests(BackupCase):
    @staticmethod
    def rows(days, **extra):
        return [{"uuid": str(day), "kind": "world", "status": "ready", "created": START - day * 86400, "locked": False, **extra} for day in days]

    def kept(self, rows, last, daily, weekly, proven=()):
        gone = {row["uuid"] for row in doomed(rows, {"last": last, "daily": daily, "weekly": weekly}, proven)}
        return [int(row["uuid"]) for row in rows if row["uuid"] not in gone]

    def test_rules(self):
        rows = self.rows(range(30))  # Thursday 31 December 2026 back to 2 December
        self.assertEqual(self.kept(rows, 2, 0, 0), [0, 1])
        self.assertEqual(self.kept(rows, 1, 4, 0), [0, 1, 2, 3])
        self.assertEqual(self.kept(rows, 1, 0, 3), [0, 4, 11])  # newest of each ISO week
        self.assertEqual(self.kept(rows, 1, 0, 0, {"9", "20"}), [0, 9])
        self.assertEqual(doomed(rows, None), [])

    def test_never_removed(self):
        rows = self.rows([0, 1]) + self.rows([2], locked=True) + self.rows([3], kind="other") + self.rows([4], kind="safety") + self.rows([5], status="busy") + self.rows([6])
        self.assertEqual([row["uuid"] for row in doomed(rows, {"last": 1, "daily": 0, "weekly": 0})], ["6", "1"])

    def test_only_the_world_in_use_proves_a_new_save(self):
        spec, name = self.config["servers"]["island"], WORLDS + "/TheIsland.ark"
        facts = {"worlds": {"TheIsland.ark": [9, 1000], "Other.ark": [9, 2000]}}
        check = self.panel.newest_save
        spec["save_verification"] = {"file": name}
        check("island", spec, facts, 1050.9)
        with self.assertRaisesRegex(RuntimeError, "900 seconds older.*clocks"):
            check("island", spec, facts, 1900)
        spec["save_verification"] = {"enabled": True, "file": name}  # the same clock, so no margin
        check("island", spec, facts, 1000.9)
        with self.assertRaisesRegex(RuntimeError, "50 seconds older than the save that was just made$"):
            check("island", spec, facts, 1050)
        check("island", spec, facts, None)
        spec["save_verification"] = {}
        check("island", spec, facts, 1900)
        self.assertIn("which one is in use is not checked", self.said[-1])

    def test_nothing_is_removed_when_backups_are_not_read_back(self):
        self.config["backup"].update(retain={"last": 1, "daily": 0, "weekly": 0}, verify=False)
        for _ in range(3):
            self.time += 3600
            self.assertTrue(self.ctl.run("backup", ["island"]))
        self.assertEqual(self.api.deleted, [])

    def test_only_after_success(self):
        self.config["backup"]["retain"] = {"last": 1, "daily": 0, "weekly": 0}
        self.ctl.run("backup", ["island"])
        first = self.newest()["uuid"]
        self.time += 3600
        self.api.broken = "cut"
        self.ctl.run("backup", ["island"])
        self.assertEqual(self.api.deleted, [])
        self.api.broken = None
        self.time += 3600
        self.assertTrue(self.ctl.run("backup", ["island"]))
        self.assertIn(first, self.api.deleted)
        self.assertEqual(len(self.panel.rows("island")), 1)
        self.api.refuse = {"delete": 403}
        self.time += 3600
        self.assertTrue(self.ctl.run("backup", ["island"]))  # the new backup still counts
        self.assertIn("not cleaned up", "\n".join(self.said))


class RestoreTests(BackupCase):
    def setUp(self):
        super().setUp()
        self.ctl.run("backup", ["island"])
        self.uuid = self.newest()["uuid"]
        self.time += 3600
        self.api.files[ISLAND].update({"TheIsland.ark": b"new" * 100, "9.arkprofile": b"later"})
        self.events.clear()
        self.api.events.clear()

    def test_restore_with_safety_backup(self):
        self.assertTrue(self.panel.restore("island", self.uuid, "web"))
        self.assertEqual(self.api.files[ISLAND]["TheIsland.ark"], WORLD["TheIsland.ark"])
        self.assertEqual(self.kinds(), ["restore_started", "restore_completed"])
        self.assertEqual(self.api.events, [])  # no start, stop or save
        safety = self.newest()
        self.assertEqual(safety["kind"], "safety")
        self.assertTrue(self.panel.restore("island", safety["uuid"], "web"))
        self.assertEqual(self.api.files[ISLAND]["TheIsland.ark"], b"new" * 100)
        self.assertIsNone(self.ctl.active)

    def test_nothing_changes_when_a_step_before_fails(self):
        for setup, text in ((lambda: self.api.refuse.update(create=400), "safety backup"), (lambda: setattr(self.api, "broken", "unreachable"), "(check)"),
                            (lambda: self.api.item(ISLAND, self.uuid).update(raw=b"broken"), "(check)")):
            self.api.refuse, self.api.broken = {}, None
            setup()
            self.assertFalse(self.panel.restore("island", self.uuid, "web"))
            self.assertEqual(self.api.restores, [])
            self.assertIn(text, self.said[-2])
            self.assertIn("Nothing was changed", self.said[-2])
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.panel.plan("island", self.uuid)

    def test_incomplete_result_is_reported(self):
        self.api.broken = "half"
        self.assertFalse(self.panel.restore("island", self.uuid, "web"))
        self.assertIn("the map does not start", self.said[-2])
        self.assertEqual(self.kinds()[-1], "restore_failed")

    def start(self):
        return self.ctl.run("start", ["island"], source="web") and self.api.events

    def test_a_map_does_not_start_after_an_unfinished_restore(self):
        self.api.broken = "half"
        self.assertFalse(self.panel.restore("island", self.uuid, "web"))
        for source in ("console", "autostart", "scheduler", "recovery", "discord"):
            self.assertFalse(self.ctl.run("start", ["island"], source=source))
        self.assertFalse(self.ctl.run("restart", ["island"]))
        self.assertEqual(self.api.events, [])
        self.assertIn("map_start_blocked", [event["kind"] for event in self.events])
        self.assertTrue(self.panel.view()["maps"][0]["unfinished"])
        self.api.broken = None
        self.assertTrue(self.panel.restore("island", self.uuid, "web"))  # a good restore ends it
        self.assertFalse(self.panel.view()["maps"][0]["unfinished"])
        self.assertTrue(self.start())

    def test_other_maps_start_and_the_operator_can_accept(self):
        self.api.broken = "half"
        self.panel.restore("island", self.uuid, "web")
        self.assertFalse(self.ctl.run("start", ["island", "ragnarok"]))
        self.assertEqual(self.api.events, [("start", RAGNAROK)])
        with self.assertRaises(ValueError):
            self.panel.accept("ragnarok")
        self.assertTrue(self.panel.command(["accept", "island"], None))
        self.assertTrue(self.start())

    def test_a_controller_that_stops_during_a_restore(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name) / "journal.sqlite3"
        self.ctl.journal = Journal(path, say=self.said.append)

        class Killed(BaseException):
            pass

        def killed(sid, number):
            raise Killed
        self.api.restore_backup = killed
        with self.assertRaises(Killed), unittest.mock.patch.object(self.ctl.journal, "finish"):
            self.panel.restore("island", self.uuid, "web")
        self.ctl.journal.close()
        self.ctl.journal = Journal(path, say=self.said.append)
        self.addCleanup(lambda: self.ctl.journal.close())
        module.restore_maps(self.ctl, resumed=False, autostart=True, blocked=False)
        self.assertEqual(self.api.events, [("start", RAGNAROK)])
        self.assertIn("THE LAST RESTORE DID NOT FINISH", "\n".join(self.said))
        self.assertIn("operation_interrupted", [event["kind"] for event in self.events])
        # The database is damaged, or removed to repair it: the map stays blocked, also for an operator.
        for damage in (lambda: path.write_bytes(b"damaged" * 100), path.unlink):
            self.ctl.journal.close()
            damage()
            self.ctl.journal = Journal(path, say=self.said.append)
            self.assertFalse(self.start())
            self.assertFalse(self.ctl.run("restart", ["island"]))
        # A mark that cannot be removed keeps blocking, now and after a restart.
        with unittest.mock.patch("ark_journal.os.unlink", side_effect=PermissionError), self.assertRaises(ValueError):
            self.panel.accept("island")
        self.assertFalse(self.start())
        self.panel.accept("island")
        self.assertTrue(self.start())
        self.assertEqual(Journal(path).unfinished, set())

    def test_no_start_when_the_marks_cannot_be_read(self):
        with unittest.mock.patch("ark_journal.os.listdir", side_effect=PermissionError):
            self.ctl.journal = Journal(pathlib.Path(tempfile.gettempdir()) / "none" / "journal.sqlite3", say=self.said.append)
        self.assertFalse(self.start())
        self.assertIn("data folder", "\n".join(self.said))
        self.api.states[ISLAND] = "running"
        self.assertTrue(self.ctl.run("save", ["island"]))
        self.assertTrue(self.ctl.run("stop", ["island"]))

    def test_a_restore_that_did_nothing_is_noticed(self):
        self.api.files[ISLAND] = dict(WORLD)  # the same sizes as in the backup
        modified = {"at": self.now()}
        listing = self.api.list_files

        def listed(sid, folder):
            data = listing(sid, folder)["data"]
            return {"data": [{"attributes": {**item["attributes"], "modified_at": dt.datetime.fromtimestamp(modified["at"], dt.timezone.utc).isoformat()}} for item in data]}
        self.api.list_files = listed
        self.api.restore_backup = lambda sid, number: self.api.statuses.update({sid: [None]})
        self.assertFalse(self.panel.restore("island", self.uuid, "web"))
        self.assertIn("TheIsland.ark was not replaced", self.said[-2])
        self.assertFalse(self.start())
        modified["at"] = START  # untouched since the backup, so it is the same file
        self.assertTrue(self.panel.restore("island", self.uuid, "web"))

    def test_a_confirmed_restore_belongs_to_one_server(self):
        with self.assertRaisesRegex(ValueError, "another server"):
            self.panel.restore("island", self.uuid, "web", expected="fedcba98")
        self.assertEqual(self.api.restores, [])

    def test_nothing_is_replaced_without_a_good_safety_backup(self):
        self.api.cut_safety = True
        self.assertFalse(self.panel.restore("island", self.uuid, "web"))
        self.assertEqual(self.api.restores, [])
        self.assertIn("(safety backup): the backup is not usable", self.said[-2])
        self.assertTrue(self.start())  # nothing was changed, so nothing is blocked

    def test_a_restore_needs_the_journal(self):
        self.ctl.journal.failed = True
        with self.assertRaisesRegex(ValueError, "journal"):
            self.panel.restore("island", self.uuid, "web")
        self.assertEqual(self.api.restores, [])

    def test_missing_survivors_are_noticed(self):
        real = self.api.restore_backup

        def partial(sid, number):
            real(sid, number)
            del self.api.files[sid]["2.arkprofile"]
        self.api.restore_backup = partial
        self.assertFalse(self.panel.restore("island", self.uuid, "web"))
        self.assertIn("1 files of survivors or tribes", self.said[-2])
        self.assertNotIn("arkprofile", "\n".join(self.said) + json.dumps(self.ctl.journal.backup_checks()))

    def test_refusals(self):
        for state in ("running", "starting", "stopping"):
            self.api.states[ISLAND] = state
            with self.assertRaisesRegex(ValueError, "Stop the map first"):
                self.panel.restore("island", self.uuid, "web")
        self.api.states[ISLAND] = "offline"
        self.api.item(ISLAND, self.uuid)["ignored_files"] = []
        with self.assertRaisesRegex(ValueError, "not made by the controller"):
            self.panel.plan("island", self.uuid)
        for alias, number in (("ragnarok", self.uuid), ("nowhere", self.uuid), ("island", "../x"), ("island", None)):
            with self.assertRaises(ValueError):
                self.panel.plan(alias, number)
        self.ctl.manual_maintenance_pending = True
        with self.assertRaises(ValueError):
            self.panel.restore("island", self.uuid, "web")
        self.assertEqual(self.api.restores, [])


class InterfaceTests(BackupCase):
    def web(self):
        web = WebConsole(self.ctl, None, pathlib.Path("none"), {}, clock=lambda: self.time)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = pathlib.Path(folder.name) / "controller.json"
        raw = json.dumps(self.config).encode()
        path.write_bytes(raw)
        web.store = module.ConfigStore(path, self.ctl, raw)
        return web

    def finish(self):
        import threading
        for thread in threading.enumerate():
            if thread.name == "ark-restore":
                thread.join(10)

    def test_dashboard(self):
        web = self.web()
        self.ctl.run("backup", ["island"])
        page = web.backup_page()
        row = page["maps"][0]["rows"][0]
        self.assertNotIn("checksum", row)
        target = {"map": "island", "uuid": row["uuid"]}
        self.assertEqual(web.backup_post("/api/backups/lock", target), {"locked": True})
        self.assertEqual(web.backup_post("/api/backups/check", target)["files"], 4)
        plan = web.backup_post("/api/backups/prepare", {**target, "offsite": False})
        with self.assertRaises(ValueError):
            web.backup_post("/api/backups/restore", {"token": plan["token"], "confirmation": "restore it"})
        with self.assertRaises(ValueError):
            web.backup_post("/api/backups/restore", {"token": plan["token"], "confirmation": "RESTORE"})  # one attempt
        self.assertEqual(self.api.restores, [])
        plan = web.backup_post("/api/backups/prepare", {**target, "offsite": False})
        web.backup_post("/api/backups/restore", {"token": plan["token"], "confirmation": "RESTORE"})
        self.finish()
        self.assertEqual((self.api.restores, web.job["state"]), ([row["uuid"]], "completed"))
        for path, data in (("/api/backups/lock", {}), ("/api/backups/other", {}), ("/api/backups/delete", target)):
            self.assertIsNone(web.backup_post(path, data))
        self.api.refuse = {"read": 403}
        with self.assertRaisesRegex(ValueError, "No permission"):
            web.backup_post("/api/backups/lock", target)
        self.assertIn("no permission", web.backup_page()["maps"][0]["error"])

    def test_a_server_error_is_tried_once_more_without_a_second_backup(self):
        make = self.api.create_backup
        for made in (False, True):
            with self.subTest(made=made):
                calls, before = [], len(self.api.stored[ISLAND])

                def flaky(*args):
                    calls.append(args)
                    if len(calls) == 1:
                        if made:
                            make(*args)
                        raise RuntimeError("API HTTP 500: backups")
                    return make(*args)
                self.api.create_backup = flaky
                self.assertTrue(self.ctl.backup.snapshot(["island"]))
                self.assertEqual((len(calls), len(self.api.stored[ISLAND]) - before), (1 if made else 2, 1))
        self.api.create_backup, self.api.refuse = make, {"create": 500}
        self.assertFalse(self.ctl.backup.snapshot(["island"]))
        self.assertIn("internal error twice", self.said[-2] + self.said[-1])

    def test_turning_on_and_rules(self):
        self.config["backup"] = {"enabled": False}
        web = self.web()
        self.assertEqual(web.backup_page(), {"on": False, "bridge": False, "maps": []})
        with self.assertRaises(ValueError):
            web.backup_post("/api/backups/retain", {"retain": {"last": 3, "daily": 0, "weekly": 0}})
        web.backup_post("/api/backups/enable", {})
        self.assertTrue(web.backup_page()["on"])
        with self.assertRaises(ValueError):
            web.backup_post("/api/backups/retain", {"retain": {"last": 0, "daily": 0, "weekly": 0}})
        web.backup_post("/api/backups/retain", {"retain": {"last": 3, "daily": 0, "weekly": 0}})
        self.assertEqual(web.backup_page()["retain"]["last"], 3)

    def test_console(self):
        wanted = []
        change = lambda **options: wanted.append(options)  # noqa: E731
        self.ctl.run("backup", ["island"])
        short = self.newest()["uuid"][:8]
        for command in (["enable"], ["retain", "3", "2", "1"], ["retain", "off"], ["restore", "island", short]):
            self.assertTrue(self.panel.command(command, change))
        self.assertEqual(wanted, [{"enable": True}, {"retain": {"last": 3, "daily": 2, "weekly": 1}}, {"retain": None}])
        self.assertEqual(self.api.restores, [])
        self.assertTrue(self.panel.command(["restore", "island", short, "confirm"], change))
        self.assertEqual(len(self.api.restores), 1)
        for command in (["status"], ["all"], [], ["retain"], ["restore", "island"]):
            self.assertFalse(self.panel.command(command, change))
        self.ctl.backup.status()
        self.ctl.backup.status(force=True)
        self.assertIn(short, "\n".join(self.said))
        self.assertIn("4 files, 2 survivors, 1 tribes", "\n".join(self.said))

    def test_check_command(self):
        servers = [{"identifier": ISLAND, "backup_limit": 0}, {"identifier": RAGNAROK, "backup_limit": 5}]
        self.assertEqual([level for level, _ in check_rows(self.ctl, servers)], ["FAIL", "WARN"])
        self.config["backup"]["retain"] = {"last": 2, "daily": 1, "weekly": 0}
        self.assertEqual([level for level, _ in check_rows(self.ctl, servers)], ["FAIL"])

    def test_events_have_texts(self):
        for kind in ("restore_started", "restore_completed", "restore_failed", "backup_check_failed"):
            self.assertIsNotNone(event_text({"kind": kind}))

    def test_api_never_empties_a_server(self):
        api, calls = module.ApiClient("https://panel.example", "none"), []
        api.call = lambda path, endpoint, payload=None, **options: calls.append((path, payload, options.get("method")))
        api.restore_backup(ISLAND, "u")
        api.delete_backup(ISLAND, "u")
        self.assertEqual(calls, [(f"/servers/{ISLAND}/backups/u/restore", {"truncate": False}, None), (f"/servers/{ISLAND}/backups/u", None, "DELETE")])


class ArchiveTests(BackupCase):
    def read(self, raw, checksum=None):
        self.panel.open = lambda *_, **__: io.BytesIO(raw)
        return self.panel.read("https://node.example/x", WORLDS, checksum or "sha1:" + hashlib.sha1(raw).hexdigest())

    def test_contents(self):
        self.assertEqual(self.read(archive(WORLD))["files"], 4)
        for raw, text in ((archive({"1.arkprofile": b"x"}), "no world file"), (archive({"TheIsland.ark": b""}), "no world file"), (archive({}), "no world file"),
                          (archive(WORLD, "ShooterGame/Saved/Config"), "outside"), (gzip.compress(b"not a tar" * 200), "damaged"), (b"", "damaged"),
                          (archive({**WORLD, "TheIsland.ark": bytes(range(256)) * 400})[:250], "damaged")):
            with self.subTest(text), self.assertRaisesRegex(RuntimeError, text):
                self.read(raw)
        for checksum in ("", "md5:x", "sha1:zz"):
            with self.subTest(checksum), self.assertRaisesRegex(RuntimeError, "no checksum" if checksum else "checksum"):
                self.read(archive(WORLD), checksum or ":")


class SwitchTests(unittest.TestCase):
    def test_switching_from_the_bridge_leaves_a_valid_configuration(self):
        config = copy.deepcopy(CONFIG)
        config["backup"] = {"enabled": True, "policy": "required", "coordinated_restart": True}
        for spec in config["servers"].values():
            spec["save_verification"] = {"enabled": True, "method": "bridge", "file": "ShooterGame/Saved/SavedArks/Map.ark"}
        module.validate_config(config)

        class Store:
            def change(self, edit):
                edit(config)
                module.validate_config(config)
        switch(Store(), enable=True)
        self.assertEqual({spec["save_verification"]["method"] for spec in config["servers"].values()}, {"pterodactyl"})
        self.assertEqual((config["backup"]["method"], config["backup"]["policy"], config["backup"]["coordinated_restart"]), ("panel", "required", False))


if __name__ == "__main__":
    unittest.main()
