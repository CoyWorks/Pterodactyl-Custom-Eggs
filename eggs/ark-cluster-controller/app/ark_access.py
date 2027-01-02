# SPDX-License-Identifier: GPL-3.0-only
"""Who may use the dashboard, and for what.

The administrator from secrets/webui.key always exists. Others are kept in secrets/webui-users.key
with a hash of their password. Every request is checked here; hiding a button is only politeness.
"""
import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import re
import secrets
import threading

OWNER = "admin"
ROLES = ("viewer", "operator", "admin")
NAME = re.compile(r"[a-z0-9_-]{2,30}")
MOST_USERS = 50
# No letters and digits that look alike. 20 characters are 99 bits, so a plain hash is enough:
# nobody can try all passwords. People cannot choose their own, because those would need a slow hash.
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"

ASSETS = ("/", "/style.css", "/app.js")
# Everything that is not named here is for administrators.
READ = {"viewer": ("/api/state", "/api/history")}
WRITE = {"operator": ("/api/prepare", "/api/action", "/api/broadcast", "/api/countdown/cancel")}

OPERATE = ("start", "save", "stop", "restart", "day")  # of /api/prepare and /api/action; backups are for administrators

_actor = threading.local()


def actor():
    """Name of the person for whom this thread works, or None."""
    return getattr(_actor, "name", None)


@contextlib.contextmanager
def acting(name):
    before, _actor.name = actor(), name
    try:
        yield
    finally:
        _actor.name = before


class Person:
    def __init__(self, name, role, maps):
        self.name, self.role, self.maps = name, role, maps

    @property
    def admin(self):
        return self.role == "admin"

    @property
    def everywhere(self):
        return self.admin or self.maps == "all"

    def sees(self, maps):
        """True when all these maps are within reach of this person."""
        return self.everywhere or bool(maps) and all(name in self.maps for name in maps)

    def may(self, method, path):
        path = path.partition("?")[0]
        if self.admin or method == "GET" and (path in ASSETS or path in READ["viewer"]):
            return True
        return method == "POST" and self.role == "operator" and path in WRITE["operator"]


def new_password():
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(4))


def digest(salt, password):
    return hashlib.sha256(bytes.fromhex(salt) + password.encode()).hexdigest()


class Access:
    def __init__(self, path, owner, say=print, write=None):
        """owner gives the complete Authorization header of the administrator; write is atomic_write."""
        self.path, self.write, self.owner, self.say = path, write, owner, say
        self.lock = threading.Lock()
        self.users, self.problem = {}, None
        try:
            if path and path.exists():
                self.users = self.validate(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            self.problem = "secrets/webui-users.key cannot be read; only admin can sign in. Correct or delete the file and restart the controller"
            say(f"Dashboard users: {self.problem} ({type(exc).__name__}).")

    @staticmethod
    def validate(users):
        for name, user in users.items():
            if (not NAME.fullmatch(name) or name == OWNER or user["role"] not in ROLES or not re.fullmatch(r"[0-9a-f]{32}", user["salt"])
                    or not re.fullmatch(r"[0-9a-f]{64}", user["hash"]) or user["maps"] != "all" and not isinstance(user["maps"], list)):
                raise ValueError("Invalid user")
        return users

    def identify(self, header):
        """The person behind an Authorization header, or None. Looked up at every request, so a removal works at once."""
        owner = self.owner()
        if owner and hmac.compare_digest(header.encode("utf-8", "replace"), owner.encode()):
            return Person(OWNER, "admin", "all")
        try:
            name, _, password = base64.b64decode(header.removeprefix("Basic "), validate=True).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeError, ValueError):
            return None
        user = self.users.get(name)
        given = digest(user["salt"] if user else "00" * 16, password)
        if not user or not hmac.compare_digest(given, user["hash"]):
            return None
        return Person(name, user["role"], user["maps"])

    def change(self, edit):
        if self.problem:
            raise ValueError(self.problem)
        with self.lock:
            users = json.loads(json.dumps(self.users))
            result = edit(users)
            try:
                self.write(self.path, (json.dumps(self.validate(users), indent=1, sort_keys=True) + "\n").encode())
            except OSError:
                raise ValueError("The users could not be stored") from None
            self.users = users
            return result

    @staticmethod
    def rights(role, maps, known):
        if role not in ROLES:
            raise ValueError("Choose what this person may do")
        if role == "admin" or maps == "all":
            return {"role": role, "maps": "all"}
        if not isinstance(maps, list) or not maps or any(name not in known for name in maps):
            raise ValueError("Choose at least one map")
        return {"role": role, "maps": sorted(set(maps))}

    @staticmethod
    def found(users, name):
        if not isinstance(name, str) or name not in users:
            raise ValueError("Unknown user")
        return users[name]

    @staticmethod
    def fresh(user):
        password, salt = new_password(), secrets.token_hex(16)
        user.update(salt=salt, hash=digest(salt, password))
        return password

    def add(self, name, role, maps, known):
        """The new password; it cannot be shown again."""
        def edit(users):
            if not isinstance(name, str) or not NAME.fullmatch(name) or name == OWNER:
                raise ValueError("Use a name of 2 to 30 small letters, digits, - or _")
            if name in users:
                raise ValueError("This name is in use")
            if len(users) >= MOST_USERS:
                raise ValueError(f"At most {MOST_USERS} users")
            users[name] = self.rights(role, maps, known)
            return self.fresh(users[name])
        return self.change(edit)

    def update(self, name, role, maps, known):
        self.change(lambda users: self.found(users, name).update(self.rights(role, maps, known)))

    def reset(self, name):
        return self.change(lambda users: self.fresh(self.found(users, name)))

    def remove(self, name):
        self.change(lambda users: self.found(users, name) and users.pop(name))

    def view(self):
        return {"error": self.problem, "users": [{"name": name, "role": user["role"], "maps": user["maps"]} for name, user in sorted(self.users.items())]}
