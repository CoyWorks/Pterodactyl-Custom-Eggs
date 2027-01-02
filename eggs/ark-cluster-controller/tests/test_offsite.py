import datetime as dt
import email.parser
import io
import pathlib
import re
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import unittest.mock
from unittest import mock

import paths  # noqa: F401
from ark_integrations import backup_settings
from ark_offsite import Bucket, Exact, Offsite, StorageError, load_key
from test_backups import ISLAND, WORLD, BackupCase, archive
from test_controller import module

SETTINGS = {"endpoint": "https://s3.example.com", "region": "eu-central-1", "bucket": "ark-backups"}


class Storage:
    """Just enough S3: keeps objects and answers the requests of Bucket."""

    def __init__(self):
        self.objects, self.broken, self.calls, self.page = {}, None, [], 1000

    def open(self, request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        name = urllib.parse.unquote(url.path).removeprefix("/ark-backups").lstrip("/")
        method = request.get_method()
        self.calls.append((method, name))
        assert request.get_header("Authorization").startswith("AWS4-HMAC-SHA256 Credential=ACCESS/")
        if self.broken == "down":
            raise OSError("cannot reach SECRET")
        if self.broken == "refused" or (self.broken, method) in (("read-only", "PUT"), ("no-delete", "DELETE"), ("no-read", "GET")) and name:
            raise urllib.error.HTTPError(request.full_url, 403, "SECRET", {}, io.BytesIO())
        if method == "PUT":
            data = b""
            while block := request.data.read(1000):
                data += block
            assert len(data) == int(request.get_header("Content-length"))
            self.objects[name] = data[:-20] + b"x" * 20 if self.broken == "changed" else data
            return io.BytesIO()
        if method == "DELETE":
            del self.objects[name]
            return io.BytesIO()
        if name:
            return io.BytesIO(self.objects[name])
        query = dict(urllib.parse.parse_qsl(url.query))
        names = sorted(key for key in self.objects if key.startswith(query["prefix"]))
        first = int(query.get("continuation-token", 0))
        rows = "".join(f"<Contents><Key>{key}</Key><Size>{len(self.objects[key])}</Size></Contents>" for key in names[first:first + self.page])
        more = first + self.page < len(names)
        return io.BytesIO((f"<ListBucketResult>{rows}<IsTruncated>{str(more).lower()}</IsTruncated>"
                           + (f"<NextContinuationToken>{first + self.page}</NextContinuationToken>" if more else "") + "</ListBucketResult>").encode())


class OffsiteCase(BackupCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.key = pathlib.Path(folder.name) / "offsite.key"
        self.key.write_text("ACCESS\nSECRET\n")
        self.config["backup"]["offsite"] = dict(SETTINGS)
        self.storage = Storage()
        self.offsite = Offsite(self.ctl, self.key, bucket=lambda settings, key: Bucket(settings, key, opener=self.storage.open))
        self.panel.open = self.open
        self.uploads = {}
        self.api.upload, self.api.decompress, self.api.delete_files = self.upload, self.decompress, self.delete_files

    def open(self, request, timeout):
        return (self.storage if "s3.example.com" in request.full_url else self.api).open(request, timeout)

    def upload(self, sid, name, stream, length, opener):
        self.api.error("upload")
        self.uploads[name] = stream.read()
        assert len(self.uploads[name]) == length

    def decompress(self, sid, name):
        self.api.error("decompress")
        with tarfile.open(fileobj=io.BytesIO(self.uploads[name])) as tar:
            for member in tar:
                self.api.files[sid][pathlib.PurePosixPath(member.name).name] = tar.extractfile(member).read()

    def delete_files(self, sid, names):
        self.api.error("remove")
        for name in names:
            self.uploads.pop(name, None)

    def backup(self, *names):
        self.assertTrue(self.ctl.run("backup", list(names or ["island"])))


class CopyTests(OffsiteCase):
    def test_every_backup_is_copied_once_and_read_back(self):
        self.backup("island", "ragnarok")
        self.assertTrue(self.offsite.wake.is_set())
        self.assertTrue(self.offsite.sweep())
        self.assertEqual(len(self.storage.objects), 2)
        name = next(iter(self.storage.objects))
        self.assertRegex(name, r"^ark-cluster/island/\d{8}T\d{6}Z_[0-9a-f-]{36}_[0-9a-f]{40}\.tar\.gz$")
        self.assertEqual(self.storage.objects[name], self.api.stored[ISLAND][0]["raw"])
        self.assertIn(("GET", name), self.storage.calls)
        self.assertEqual(self.kinds().count("backup_copied"), 2)
        puts = [call for call in self.storage.calls if call[0] == "PUT"]
        self.assertTrue(self.offsite.sweep())
        self.assertEqual([call for call in self.storage.calls if call[0] == "PUT"], puts)

    def test_only_backups_that_were_read_back(self):
        self.config["backup"] = {"enabled": True, "method": "panel", "verify": False}
        self.backup()
        self.config["backup"] = {"enabled": True, "method": "panel", "offsite": dict(SETTINGS)}
        self.assertTrue(self.offsite.sweep())
        self.assertEqual(self.storage.objects, {})

    def test_a_damaged_copy_is_removed_and_made_again(self):
        self.backup()
        self.storage.broken = "changed"
        self.assertFalse(self.offsite.sweep())
        self.assertEqual(self.storage.objects, {})
        self.assertIn("not usable", self.offsite.view()["maps"][0]["error"])
        self.storage.broken = None
        self.assertTrue(self.offsite.sweep())
        self.assertEqual(len(self.storage.objects), 1)
        self.assertIsNone(self.offsite.view()["maps"][0]["error"])

    def test_a_copy_that_could_not_be_read_back_does_not_count_yet(self):
        self.backup()
        self.storage.broken = "no-read"
        self.assertFalse(self.offsite.sweep())
        self.assertEqual(len(self.storage.objects), 1)
        self.assertFalse(self.offsite.sweep())
        self.assertNotIn("backup_copied", self.kinds())
        self.storage.broken = None
        self.assertTrue(self.offsite.sweep())
        self.assertEqual(sum(call[0] == "PUT" for call in self.storage.calls), 1)
        name = next(iter(self.storage.objects))
        self.ctl.journal.execute("DELETE FROM backup_checks WHERE uuid LIKE 'offsite:%'", ())  # a new installation
        self.storage.objects[name] = b"broken"
        self.assertTrue(self.offsite.sweep())
        self.assertEqual(self.storage.objects[name], self.api.stored[ISLAND][0]["raw"])

    def test_failures_are_told_once_without_secrets(self):
        self.backup()
        self.storage.broken = "down"
        self.assertFalse(self.offsite.sweep())
        self.assertFalse(self.offsite.sweep())
        self.assertEqual(self.kinds().count("backup_copy_failed"), 1)
        self.storage.broken = "refused"
        self.assertFalse(self.offsite.sweep())
        self.storage.broken = None
        self.api.broken = "unreachable"
        self.assertFalse(self.offsite.sweep())
        self.assertIn("could not be downloaded from the node", self.offsite.states["island"]["error"])
        self.key.write_text("one line")
        self.offsite.cache = None
        self.assertFalse(self.offsite.sweep())
        self.assertIn("two lines", self.offsite.states["island"]["error"])
        self.assertNotIn("SECRET", "".join(self.said) + str(self.events))

    def test_retention_and_backups_that_the_panel_removed(self):
        self.config["backup"]["offsite"]["retain"] = {"last": 2, "daily": 0, "weekly": 0}
        self.storage.page = 1  # also tests a list of several pages
        self.storage.objects["ark-cluster/island/notes.txt"] = b"mine"
        for _ in range(3):
            self.backup()
            self.assertTrue(self.offsite.sweep())
            self.api.stored[ISLAND].clear()
            self.time += 86400
        copies = self.offsite.rows(refresh=True)["island"]
        self.assertEqual(len(copies), 2)
        self.assertGreater(copies[0]["created"], copies[1]["created"])
        self.assertIn("ark-cluster/island/notes.txt", self.storage.objects)
        self.storage.broken = "no-delete"
        self.backup()
        self.assertTrue(self.offsite.sweep())  # the new copy still counts
        self.assertIn("not cleaned up", "\n".join(self.said))

    def test_one_copy_uses_one_storage(self):
        """The settings change during the upload: the check and the cleaning up stay with the first storage."""
        self.config["backup"]["offsite"]["retain"] = {"last": 1, "daily": 0, "weekly": 0}
        self.backup()
        self.offsite.sweep()
        self.time += 86400
        self.backup()
        put, used = Bucket.put, []

        def changed(bucket, *args):
            put(bucket, *args)
            self.config["backup"]["offsite"] = {**SETTINGS, "bucket": "other", "prefix": "elsewhere", "retain": {"last": 5, "daily": 0, "weekly": 0}}
        with unittest.mock.patch.object(Bucket, "put", changed), unittest.mock.patch.object(self.storage, "open", wraps=self.storage.open) as opened:
            self.offsite.bucket_class = lambda settings, key: Bucket(settings, key, opener=opened)
            self.assertTrue(self.offsite.copy("island"))
            used = {urllib.parse.urlsplit(call.args[0].full_url).path.split("/")[1] for call in opened.call_args_list}
        self.assertEqual(used, {"ark-backups"})
        self.assertEqual(len(self.storage.objects), 1)

    def test_without_settings_nothing_happens(self):
        self.config["backup"].pop("offsite")
        self.backup()
        self.assertTrue(self.offsite.sweep())
        self.assertIsNone(self.offsite.view())
        self.assertEqual(self.storage.calls, [])
        with self.assertRaisesRegex(ValueError, "not set up"):
            self.offsite.command(["now"])


class RestoreTests(OffsiteCase):
    def setUp(self):
        super().setUp()
        self.backup()
        self.offsite.sweep()
        self.uuid = self.newest()["uuid"]
        self.api.stored[ISLAND].clear()  # the node was lost
        self.time += 3600
        self.api.files[ISLAND] = {"TheIsland.ark": b"new"}
        self.api.events.clear()

    def test_world_comes_back_without_the_backup_of_the_panel(self):
        self.assertTrue(self.offsite.restore("island", self.uuid, "web"))
        self.assertEqual(self.api.files[ISLAND], WORLD)
        self.assertEqual((self.uploads, self.api.events, self.newest()["kind"]), ({}, [], "safety"))

    def test_nothing_changes_when_a_step_before_fails(self):
        name = next(iter(self.storage.objects))
        good = self.storage.objects[name]
        for setup, text in ((lambda: self.api.refuse.update(upload=403), "(upload)"), (lambda: self.api.refuse.update(create=400), "(safety backup)"),
                            (lambda: self.storage.objects.update({name: b"broken"}), "(check): the copy is not usable")):
            self.api.refuse, self.storage.objects[name] = {}, good
            setup()
            self.assertFalse(self.offsite.restore("island", self.uuid, "web"))
            self.assertIn(text, self.said[-2])
            self.assertIn("Nothing was changed", self.said[-2])
            self.assertEqual(self.api.files[ISLAND], {"TheIsland.ark": b"new"})

    def test_a_copy_that_changes_after_the_check_is_never_unpacked(self):
        name = next(iter(self.storage.objects))
        upload = self.api.upload

        def swapped(sid, file, stream, length, opener):
            stream.stream = io.BytesIO(b"x" * length)  # the storage gives other bytes the second time
            upload(sid, file, stream, length, opener)
        self.api.upload = swapped
        self.assertFalse(self.offsite.restore("island", self.uuid, "web"))
        self.assertIn(name, self.storage.objects)
        self.assertIn("(upload): the copy changed in the storage while it was used. Nothing was changed", self.said[-2])
        self.assertEqual((self.api.files[ISLAND], self.uploads), ({"TheIsland.ark": b"new"}, {}))
        self.assertTrue(self.ctl.run("start", ["island"]))

    def test_a_new_configuration_never_moves_a_restore_to_another_server(self):
        """The name gets another server while the restore waits for the lock."""
        other, touched = "fedcba98", []
        self.api.files[other], self.api.stored[other], self.api.states[other] = {"TheIsland.ark": b"new"}, [], "offline"
        for name in ("upload", "decompress", "delete_files"):
            real = getattr(self.api, name)
            setattr(self.api, name, lambda sid, *rest, real=real: touched.append(sid) or real(sid, *rest))
        plan = self.offsite.plan

        def moved(alias, uuid):
            self.ctl.servers["island"]["id"] = other
            return plan(alias, uuid)
        with unittest.mock.patch.object(self.offsite, "plan", moved):
            with self.assertRaisesRegex(ValueError, "another server"):
                self.offsite.restore("island", self.uuid, "web", expected=ISLAND)
            self.assertEqual(touched, [])
            self.assertTrue(self.offsite.restore("island", self.uuid, "console"))
        self.assertEqual(set(touched), {other})
        self.assertEqual(self.api.files[ISLAND], {"TheIsland.ark": b"new"})
        self.assertEqual(self.api.files[other], WORLD)

    def test_an_empty_new_server_needs_no_safety_backup(self):
        self.api.files[ISLAND] = {}
        self.assertTrue(self.offsite.restore("island", self.uuid, "web"))
        self.assertEqual((self.api.files[ISLAND], self.api.stored[ISLAND]), (WORLD, []))

    def test_failed_unpacking_and_leftover_file(self):
        self.api.refuse = {"decompress": 500, "remove": 403}
        self.assertFalse(self.offsite.restore("island", self.uuid, "web"))
        text = "\n".join(self.said)
        self.assertIn("the map does not start", text)
        self.assertRegex(text, r"remove the file ark-restore-[0-9a-f]{16}\.tar\.gz")

    def test_refusals(self):
        self.api.states[ISLAND] = "running"
        with self.assertRaisesRegex(ValueError, "Stop the map first"):
            self.offsite.restore("island", self.uuid, "web")
        for alias, number in (("ragnarok", self.uuid), ("nowhere", self.uuid), ("island", None)):
            with self.assertRaises(ValueError):
                self.offsite.restore(alias, number, "web")
        self.assertEqual(self.uploads, {})

    def test_console(self):
        self.panel.command(["offsite"], None)
        self.assertIn(self.uuid[:8], "\n".join(self.said))
        self.panel.command(["offsite", "verify", "island"], None)
        self.assertIn("readable: 4 files", self.said[-1])
        self.panel.command(["offsite", "restore", "island", self.uuid[:8]], None)
        self.assertEqual(self.api.files[ISLAND], {"TheIsland.ark": b"new"})
        self.panel.command(["offsite", "restore", "island", self.uuid[:8], "confirm"], None)
        self.assertEqual(self.api.files[ISLAND], WORLD)
        for wrong in (["offsite", "x"], ["offsite", "restore", "island"], ["offsite", "restore", "island", "00"], ["offsite", "verify", "ragnarok"]):
            with self.assertRaises(ValueError):
                self.panel.command(wrong, None)
        self.assertEqual(self.offsite.check_row()[0], "OK")
        self.storage.broken = "refused"
        self.assertEqual(self.offsite.check_row()[0], "FAIL")

    def test_a_page_never_waits_twice_for_a_storage_that_is_down(self):
        self.storage.broken, self.offsite.cache = "down", None
        before = len(self.storage.calls)
        for _ in range(3):
            self.assertIn("cannot be reached", self.offsite.view()["error"])
        self.assertEqual(len(self.storage.calls) - before, 1)


class SmallTests(unittest.TestCase):
    def test_settings(self):
        def parse(**changes):
            return backup_settings({"backup": {"enabled": True, "method": "panel", "offsite": {**SETTINGS, **changes}}})["offsite"]
        self.assertEqual(parse()["prefix"], "ark-cluster")
        self.assertEqual(parse(endpoint="http://192.168.1.5:9000")["endpoint"], "http://192.168.1.5:9000")
        for wrong in ({"endpoint": "http://s3.example.com"}, {"endpoint": "http://8.8.8.8"}, {"endpoint": "https://user@s3.example.com"}, {"endpoint": "https://s3.example.com/x"},
                      {"endpoint": None}, {"region": "a b"}, {"bucket": "A"}, {"prefix": "../x"}, {"prefix": ""}, {"retain": {"last": 0, "daily": 0, "weekly": 0}}, {"key": "x"}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                parse(**wrong)
        for base in ({"verify": False}, {"method": "bridge"}):
            with self.assertRaises(ValueError):
                backup_settings({"backup": {"enabled": True, "method": "panel", "offsite": SETTINGS, **base}})

    def test_key_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "offsite.key"
            for text in (None, "one", "a\nb\nc", "a b\nc"):
                if text:
                    path.write_text(text)
                with self.assertRaises(StorageError):
                    load_key(path)
            path.write_text("a\r\n\r\nb\r\n")
            self.assertEqual(load_key(path), ["a", "b"])

    def test_signature(self):
        """The same request signed with botocore gives this value."""
        now = dt.datetime(2027, 1, 1, 12, tzinfo=dt.timezone.utc)
        request = Bucket({"endpoint": "https://s3.example.com", "region": "eu-central-1", "bucket": "b"}, ("AK", "SK"), now=lambda: now).request(
            "GET", query={"list-type": "2", "prefix": "a b/", "continuation-token": "x+/="})
        self.assertTrue(request.get_header("Authorization").endswith("7d5aebf10136d5e17a2c39b5e65015caac9ce26a6e1a7195baea04bb905e211e"))

    def test_short_stream_is_an_error(self):
        with self.assertRaises(StorageError):
            stream = Exact(io.BytesIO(b"abc"), 10)
            while stream.read(2):
                pass

    def test_upload_to_the_node(self):
        raw, sent = archive(WORLD), []

        def opener(request, timeout):
            body = b""
            while block := request.data.read(777):
                body += block
            self.assertEqual(len(body), int(request.get_header("Content-length")))
            sent.append((request, body))
            return io.BytesIO()
        api = module.ApiClient.__new__(module.ApiClient)
        with mock.patch.object(api, "request", create=True, return_value={"attributes": {"url": "https://node.example/upload/file?token=SECRET"}}):
            api.upload("x", "a.tar.gz", io.BytesIO(raw), len(raw), opener)
            request, body = sent[0]
            message = email.parser.BytesParser().parsebytes(b"Content-Type: " + request.get_header("Content-type").encode() + b"\r\n\r\n" + body)
            part = message.get_payload()[0]
            self.assertIn('name="files"; filename="a.tar.gz"', part["Content-Disposition"])
            self.assertTrue(re.search(re.escape(raw), body))
            with self.assertRaisesRegex(RuntimeError, "ended too early"):
                api.upload("x", "a", io.BytesIO(raw[:-5]), len(raw), opener)
            for failure, text in ((urllib.error.HTTPError("SECRET", 413, "SECRET", {}, io.BytesIO()), "upload limit"), (OSError("SECRET"), "could not be sent")):
                with self.assertRaisesRegex(RuntimeError, text) as caught:
                    api.upload("x", "a", io.BytesIO(raw), len(raw), mock.Mock(side_effect=failure))
                self.assertNotIn("SECRET", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
