# SPDX-License-Identifier: GPL-3.0-only
"""Copies of world backups in S3 storage, for when the node itself is lost.

Only backups that were read back are copied. The archive goes straight from the node to the storage,
without using disk space here, and is read back from there before it counts. Removing a backup in the
panel never removes its copy. A copy can be restored without the panel's own backup.
"""
import datetime as dt
import hashlib
import hmac
import html
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request

from ark_backups import Broken, doomed, Hashed, world_folder, world_name
from ark_integrations import USER_AGENT, backup_settings

SWEEP_SECONDS = 3600
RETRY_SECONDS = (300, 900, 3600)
FRESH_SECONDS = 300
LARGEST = 5 * 1024 ** 3  # one upload to S3
OBJECT = re.compile(r"(\d{8}T\d{6}Z)_([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})_([0-9a-f]{40})\.tar\.gz")


class StorageError(RuntimeError):
    """A readable reason, without addresses or keys."""


class BadCopy(StorageError):
    """The copy was read and is not usable."""


def load_key(path):
    """(access key, secret key): two lines in secrets/offsite.key."""
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, UnicodeError):
        lines = []
    if len(lines) != 2 or any(not line.isascii() or not line.isprintable() or " " in line for line in lines):
        raise StorageError("secrets/offsite.key must contain two lines: the access key and the secret key")
    return lines


class Bucket:
    """The five S3 requests that are needed here, signed with AWS Signature Version 4."""

    def __init__(self, settings, key, *, opener=None, now=lambda: dt.datetime.now(dt.timezone.utc)):
        self.base, self.region, self.bucket = settings["endpoint"].rstrip("/"), settings["region"], settings["bucket"]
        self.access, self.secret = key
        self.open = opener or urllib.request.build_opener(NoRedirect()).open
        self.now = now

    def request(self, method, name="", query=None, data=None, length=None):
        stamp = self.now().strftime("%Y%m%dT%H%M%SZ")
        path = urllib.parse.quote(f"/{self.bucket}" + (f"/{name}" if name else ""), safe="/-_.~")
        query = "&".join(f"{urllib.parse.quote(key, safe='-_.~')}={urllib.parse.quote(value, safe='-_.~')}" for key, value in sorted((query or {}).items()))
        # The body is not part of the signature, because it is streamed. It is read back afterwards.
        signed = {"host": urllib.parse.urlsplit(self.base).netloc, "x-amz-content-sha256": "UNSIGNED-PAYLOAD", "x-amz-date": stamp}
        names = ";".join(signed)
        canonical = "\n".join((method, path, query, *(f"{key}:{value}" for key, value in signed.items()), "", names, "UNSIGNED-PAYLOAD"))
        scope = f"{stamp[:8]}/{self.region}/s3/aws4_request"
        text = "\n".join(("AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()))
        key = ("AWS4" + self.secret).encode()
        for part in (stamp[:8], self.region, "s3", "aws4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, text.encode(), hashlib.sha256).hexdigest()
        headers = {"X-Amz-Date": stamp, "X-Amz-Content-Sha256": "UNSIGNED-PAYLOAD", "User-Agent": USER_AGENT,
                   "Authorization": f"AWS4-HMAC-SHA256 Credential={self.access}/{scope}, SignedHeaders={names}, Signature={signature}"}
        if data is not None:
            headers.update({"Content-Length": str(length), "Content-Type": "application/gzip"})
        return urllib.request.Request(self.base + path + (f"?{query}" if query else ""), data=data, headers=headers, method=method)

    def send(self, *args, timeout=60, **options):
        try:
            return self.open(self.request(*args, **options), timeout=timeout)
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise StorageError({401: "the storage refuses the key", 403: "the storage refuses the key, or the key may not do this",
                                404: "the storage does not know this bucket or file", 301: "the region or endpoint is wrong", 307: "the region or endpoint is wrong",
                                400: "the storage refuses the request; check the region and the endpoint"}.get(code, f"the storage answered HTTP {code}")) from None
        except OSError as exc:
            raise StorageError(f"the storage cannot be reached ({type(exc.__cause__ or exc).__name__})") from None

    def put(self, name, stream, length):
        self.send("PUT", name, data=Exact(stream, length), length=length, timeout=300).close()

    def delete(self, name):
        self.send("DELETE", name).close()

    def list(self, prefix):
        """{name: bytes} of everything under a prefix."""
        found, query = {}, {"list-type": "2", "prefix": prefix}
        for _ in range(100):
            with self.send("GET", query=query, timeout=20) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise StorageError("the list of the storage is too large")
            text = raw.decode("utf-8", "replace")
            if "ListBucketResult" not in text:
                raise StorageError("the storage gave an unexpected answer; check the endpoint")
            for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.DOTALL):
                name, size = re.search(r"<Key>(.*?)</Key>", block, re.DOTALL), re.search(r"<Size>(\d+)</Size>", block)
                if name and size:
                    found[html.unescape(name[1])] = int(size[1])
            token = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text, re.DOTALL)
            if "<IsTruncated>true</IsTruncated>" not in text or not token:
                return found
            query["continuation-token"] = html.unescape(token[1])
        raise StorageError("the list of the storage is too long")


class Offsite:
    def __init__(self, ctl, key_path, *, bucket=Bucket):
        self.ctl, self.panel, self.key_path, self.bucket_class = ctl, ctl.backup.panel, key_path, bucket
        self.lock = threading.Lock()  # one copy at a time
        self.cache = None  # (time, settings, {alias: rows})
        self.trouble = None  # (time, settings, error), so that a page never waits for a storage that is down
        self.states = {}  # alias -> {"at", "error"}
        self.copying = None
        self.failures = 0
        self.wake, self.stop = threading.Event(), False
        self.thread = None
        self.panel.after_backup = self.wake.set
        self.panel.offsite = self

    def settings(self):
        settings = backup_settings(self.ctl.config)
        return settings["offsite"] if settings["enabled"] else None

    def bucket(self):
        """The storage with the settings of this moment; one operation uses one of these from start to end."""
        settings = self.settings()
        if not settings:
            raise StorageError("copies outside the node are turned off")
        bucket = self.bucket_class(settings, load_key(self.key_path))
        bucket.settings = settings
        return bucket

    # --- Reading ---

    def rows(self, *, refresh=False, bucket=None):
        """{alias: copies, newest first}, in the form that the retention rules also use."""
        settings, now = bucket.settings if bucket else self.settings(), self.ctl.clock()
        if not refresh and self.cache and self.cache[1] == settings and now - self.cache[0] < FRESH_SECONDS:
            return self.cache[2]
        found, bucket = {}, bucket or self.bucket()
        settings = bucket.settings
        for name, size in bucket.list(settings["prefix"] + "/").items():
            alias, _, file = name.removeprefix(settings["prefix"] + "/").partition("/")
            match = OBJECT.fullmatch(file)
            if match and size:
                created = dt.datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
                found.setdefault(alias, []).append({"object": name, "uuid": match[2], "checksum": "sha1:" + match[3], "created": created, "bytes": size,
                                                    "kind": "world", "status": "ready", "locked": False})
        for rows in found.values():
            rows.sort(key=lambda row: row["created"], reverse=True)
        self.cache, self.trouble = (now, settings, found), None
        return found

    def find(self, alias, uuid):
        if not self.settings() or alias not in self.ctl.servers:
            raise ValueError("Unknown copy")
        row = next((row for row in self.rows(refresh=True).get(alias, []) if row["uuid"] == uuid), None)
        if row is None:
            raise ValueError("Unknown copy")
        return row

    def check(self, alias, row, bucket=None, spec=None):
        """Download a copy and read every file in it."""
        spec = spec or self.ctl.servers[alias]
        try:
            return self.panel.read((bucket or self.bucket()).request("GET", row["object"]), world_folder(spec), row["checksum"], world_name(spec))
        except Broken as exc:
            raise BadCopy(f"the copy is not usable: {exc}") from None
        except (OSError, ValueError) as exc:
            raise StorageError(f"the copy could not be downloaded ({type(exc).__name__})") from None

    # --- Copying ---

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-offsite", daemon=True)
        self.thread.start()

    def close(self):
        self.stop = True
        self.wake.set()

    def loop(self):
        delay = 120
        while True:
            self.wake.wait(delay)
            self.wake.clear()
            if self.stop:
                return
            try:
                self.failures = 0 if self.sweep() else self.failures + 1
            except Exception as exc:
                self.failures += 1
                self.ctl.say(f"Copying backups failed ({type(exc).__name__}); trying again later.")
            delay = RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS)) - 1] if self.failures else SWEEP_SECONDS

    def sweep(self):
        """Copy the newest good backup of every map that has no copy yet. True when nothing failed."""
        if not self.settings() or not self.ctl.enabled:
            return True
        good = True
        with self.lock:
            for alias, spec in list(self.ctl.servers.items()):
                if self.stop:
                    return True
                if not spec.get("enabled", True):
                    continue
                before = self.states.get(alias, {})
                try:
                    copied = self.copy(alias)
                except (RuntimeError, OSError, ValueError) as exc:
                    good = False
                    reason = str(exc) if isinstance(exc, StorageError) else "the panel did not answer" if str(exc).startswith("API ") else str(exc) or type(exc).__name__
                    self.states[alias] = {**before, "error": reason}
                    if before.get("error") != reason:
                        self.ctl.say(f"{alias}: backup not copied outside the node: {reason}.")
                        self.ctl.emit("backup_copy_failed", map=alias, reason=reason)
                    continue
                finally:
                    self.copying = None
                self.states[alias] = {"at": copied or before.get("at"), "error": None}
        return good

    def copy(self, alias):
        """Time of the backup that was copied now, or None when there was nothing to do. The configuration can change
        meanwhile, so everything here uses the storage and the map as they were at the beginning."""
        bucket, spec = self.bucket(), self.ctl.servers[alias]
        row = next((row for row in self.panel.rows(alias) if row["kind"] == "world" and row["status"] == "ready" and row["check"] and row["check"]["ok"]), None)
        if row is None:
            return None
        if self.ctl.servers.get(alias, {}).get("id") != spec["id"]:
            raise StorageError("the configuration changed meanwhile")
        there = next((copy for copy in self.rows(bucket=bucket).get(alias, []) if copy["uuid"] == row["uuid"]), None)
        mark = "offsite:" + row["uuid"]
        if there and self.ctl.journal.backup_checks().get(mark, {}).get("ok"):
            return None
        if row["bytes"] > LARGEST:
            raise StorageError("the backup is larger than 5 GB")
        self.copying = alias
        if there:  # the upload finished earlier, but reading it back did not
            try:
                self.ctl.journal.backup_checked(mark, True, self.check(alias, there, bucket, spec))
                return row["created"]
            except BadCopy:
                bucket.delete(there["object"])
        stamp = dt.datetime.fromtimestamp(row["created"], dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        name = f"{bucket.settings['prefix']}/{alias}/{stamp}_{row['uuid']}_{row['checksum'].removeprefix('sha1:')}.tar.gz"
        url = self.ctl.api.backup_url(spec["id"], row["uuid"])
        try:
            source = self.panel.open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=60)
        except OSError as exc:
            # The address contains a key, so never show the original error.
            raise StorageError(f"the backup could not be downloaded from the node ({type(exc).__name__})") from None
        with source:
            bucket.put(name, source, row["bytes"])
        self.cache = None
        copy = {**row, "object": name}
        try:
            self.ctl.journal.backup_checked(mark, True, self.check(alias, copy, bucket, spec))
        except BadCopy:
            bucket.delete(name)  # never keep something that looks like a copy but is not
            raise
        self.ctl.say(f"{alias}: backup copied outside the node and read back, {row['bytes'] / 1048576:.1f} MB.")
        self.ctl.emit("backup_copied", map=alias)
        self.prune(alias, bucket)
        return row["created"]

    def prune(self, alias, bucket):
        """Only directly after a new copy was read back."""
        try:
            rows = self.rows(refresh=True, bucket=bucket).get(alias, [])
            for row in doomed(rows, bucket.settings["retain"], {row["uuid"] for row in rows[:1]}):
                bucket.delete(row["object"])
                self.ctl.say(f"{alias}: old copy of {dt.datetime.fromtimestamp(row['created']):%Y-%m-%d %H:%M} removed from the storage.")
            self.cache = None
        except (RuntimeError, OSError) as exc:
            self.ctl.say(f"{alias}: old copies not cleaned up ({exc}); the new one is safe.")

    # --- Restoring ---

    def plan(self, alias, uuid):
        row = self.find(alias, uuid)
        if self.ctl.state(alias) != "offline":
            raise ValueError("Stop the map first; a world can only be restored while the map is offline")
        return {**row, "name": f"the copy of {dt.datetime.fromtimestamp(row['created']):%Y-%m-%d %H:%M}"}

    def restore(self, alias, uuid, source, *, expected=None):
        """Like a normal restore, but the files come from the storage: upload the archive and unpack it."""
        file = f"ark-restore-{secrets.token_hex(8)}.tar.gz"

        def upload(row, sid):
            # The storage could give other bytes than at the check, so these are checked as well, before they are unpacked.
            with self.bucket().send("GET", row["object"]) as response:
                stream = Hashed(response)
                self.ctl.api.upload(sid, file, stream, row["bytes"], self.panel.open)
            if stream.size != row["bytes"] or "sha1:" + stream.digest.hexdigest() != row["checksum"]:
                raise RuntimeError("the copy changed in the storage while it was used")

        def cleanup(sid):
            try:
                self.ctl.api.delete_files(sid, [file])
            except (RuntimeError, OSError):
                self.ctl.say(f"{alias}: remove the file {file} from the map yourself; that needs File > Delete.")
        return self.panel.carry_out(alias, source, lambda: self.plan(alias, uuid), lambda row: self.check(alias, row),
                                    lambda row, sid: self.ctl.api.decompress(sid, file), prepare=upload, cleanup=cleanup, expected=expected)

    # --- Console and dashboard ---

    def view(self):
        if not self.settings():
            return None
        settings, now = self.settings(), self.ctl.clock()
        if self.trouble and self.trouble[1] == settings and now - self.trouble[0] < 60:
            rows, error = {}, self.trouble[2]
        else:
            try:
                rows, error = self.rows(), None
            except (RuntimeError, OSError) as exc:
                rows, error = {}, str(exc)
                self.trouble = (now, settings, error)
        return {"error": error, "copying": self.copying, "maps": [
            {"map": alias, "error": self.states.get(alias, {}).get("error"), "rows": [{key: row[key] for key in ("uuid", "created", "bytes")} for row in rows.get(alias, [])]}
            for alias, spec in self.ctl.servers.items() if spec.get("enabled", True)]}

    def command(self, parts):
        if not self.settings():
            raise ValueError("Copies outside the node are not set up; add backup.offsite to the configuration")
        if parts == ["now"]:
            self.failures = 0
            self.wake.set()
            self.ctl.say("Looking for backups to copy.")
        elif parts[:1] in (["verify"], ["restore"]) and len(parts) >= 2 and parts[1] in self.ctl.servers:
            alias, rows = parts[1], self.rows(refresh=True).get(parts[1], [])
            if parts[0] == "verify" and len(parts) == 2:
                if not rows:
                    raise ValueError("This map has no copies")
                facts = self.check(alias, rows[0])
                self.ctl.say(f"{alias}: the newest copy is readable: {facts['files']} files, {facts['profiles']} survivors, {facts['tribes']} tribes.")
                return
            found = [row for row in rows if len(parts) in (3, 4) and len(parts[2]) >= 8 and row["uuid"].startswith(parts[2])]
            if parts[0] == "verify" or len(found) != 1:
                raise ValueError("Use backup offsite restore MAP ID; backup offsite shows the IDs")
            row = self.plan(alias, found[0]["uuid"])
            if parts[3:] != ["confirm"]:
                self.ctl.say(f"This replaces the world of {alias} with {row['name']}, after a safety backup. To continue, type: backup offsite restore {alias} {parts[2]} confirm")
                return
            self.restore(alias, row["uuid"], "console")
        elif not parts or parts == ["status"]:
            view = self.view()
            if view["error"]:
                self.ctl.say(f"Storage: {view['error']}.")
            for item in view["maps"]:
                if item["error"]:
                    self.ctl.say(f"{item['map']}: last copy failed: {item['error']}")
                for row in item["rows"][:10]:
                    self.ctl.say(f"{item['map']}: {row['uuid'][:8]} | {dt.datetime.fromtimestamp(row['created']):%Y-%m-%d %H:%M} | {row['bytes'] / 1048576:.1f} MB")
                if not item["rows"] and not view["error"]:
                    self.ctl.say(f"{item['map']}: no copies yet.")
        else:
            raise ValueError("Use backup offsite [status|now|verify MAP|restore MAP ID]")

    def check_row(self):
        """One line for the check command."""
        try:
            count = sum(map(len, self.rows(refresh=True).values()))
        except (RuntimeError, OSError) as exc:
            return "FAIL", f"copies outside the node: {exc}"
        return "OK", f"storage outside the node answers; {count} copies. Writing is only tested by the first copy"


class Exact:
    """Exactly this many bytes of a stream; a shorter one must not become a cut-off file."""

    def __init__(self, stream, length):
        self.stream, self.left = stream, length

    def read(self, amount=65536):
        block = self.stream.read(min(amount, self.left) if amount >= 0 else self.left)
        if not block and self.left:
            raise StorageError("the download from the node ended too early")
        self.left -= len(block)
        return block


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
