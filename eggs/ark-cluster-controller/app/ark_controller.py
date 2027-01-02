# SPDX-License-Identifier: GPL-3.0-only
"""Pterodactyl cluster controller. Python 3.12+, standard library only."""
import concurrent.futures
import datetime
import io
import math
import secrets
import socket
import struct
import copy
import ipaddress
import os
import shlex
import tempfile
import threading
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from ark_maintenance import PlayerAwareness, Scheduler, announcement_text, count_players, player_settings, schedule_settings, parse_delay
from ark_access import actor
from ark_activity import Activity
from ark_backups import BackupMethod, PanelBackups, switch
from ark_integrations import BackupClient, DiscordNotifier, event_severity, backup_settings, discord_settings, TransientMetadataError, CONTROLLER_VERSION, USER_AGENT
from ark_discord_bot import Bot, bot_settings
from ark_game import GameUpdates, game_check_enabled
from ark_inventory import Inventory, discovery_enabled, startup_facts
from ark_journal import AlreadyRunning, InstanceLock, Journal
from ark_mod_list import ModList, list_settings
from ark_mods import Mods, mod_check_enabled, startup_mods
from ark_offsite import Offsite
from ark_paths import LayoutError, is_example, locate, make_folders
from ark_player_list import PlayerList
from ark_profiles import Profiles
from ark_recovery import CrashRecovery, restart_mode
from ark_schedules import Schedules
from ark_sleep import Sleep, sleep_minutes
from ark_settings import SettingsReader, exclusive_join, expand_startup, read_mode, startup_overrides, startup_variable
from ark_settings_edit import SettingsEditor
from ark_setup import QUICKSTART, ensure_web_key, prepare_files, protect_keys, run_check
from ark_updates import UpdateChecker, update_check_enabled
from ark_save_verification import SaveVerifier, verification_settings, backup_freshness
ROOT = pathlib.Path(__file__).resolve().parent.parent  # the server root, above app/
VERSION = CONTROLLER_VERSION
UPDATE_WINDOW_SECONDS = 600
UPDATE_MARKER_SECONDS = 3600
START_ATTEMPTS = 4
PLAYER_COUNT_SECONDS = 55  # at most about once a minute per map
PLAYER_COUNT_TIMEOUT = 3
START_RETRY_SECONDS = 5
STATES = ("offline", "starting", "running", "stopping")
RCON_PRIVATE_NETWORKS = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fc00::/7", "::1/128"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ApiClient:
    def __init__(self, panel_url, key_path):
        url = urllib.parse.urlsplit(panel_url)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment
                or url.path not in ("", "/")):
            raise ValueError("panel_url must be an HTTPS origin without credentials or a path")
        self.base = panel_url.rstrip("/")
        self.key_path = pathlib.Path(key_path)
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, server_id, endpoint, payload=None, *, timeout=15, max_bytes=None, raw=False):
        return self.call(f"/servers/{server_id}/{endpoint}", endpoint, payload, timeout=timeout, max_bytes=max_bytes, raw=raw)

    def call(self, path, endpoint, payload=None, *, timeout=15, max_bytes=None, raw=False, content=None, method=None):
        """content sends these exact bytes; payload is sent as JSON."""
        writing = payload is not None or content is not None or method is not None
        try:
            token = self.key_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = ""
        if not token:
            raise RuntimeError("secrets/api.key is missing or empty; run setup")
        req = urllib.request.Request(
            f"{self.base}/api/client{path}",
            data=content if content is not None else None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                     "Content-Type": "application/json" if content is None else "text/plain", "User-Agent": USER_AGENT},
            method=method or ("POST" if writing else "GET"),
        )
        try:
            with self.opener.open(req, timeout=timeout) as result:
                body = result.read() if max_bytes is None else result.read(max_bytes + 1)
                if max_bytes is not None and len(body) > max_bytes:
                    raise RuntimeError("API response too large")
                return body if raw else json.loads(body) if body else None
        except urllib.error.HTTPError as exc:
            error = TransientMetadataError if not writing and (exc.code in (404, 408, 429) or 500 <= exc.code <= 599) else RuntimeError
            raise error(f"API HTTP {exc.code}: {endpoint}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            error = TransientMetadataError if not writing else RuntimeError
            raise error(f"API connection failed: {type(exc).__name__}") from None

    def permissions(self, server_id):
        """Subuser permissions of this key's account; ["*"] for an owner or administrator."""
        found = self.call(f"/servers/{server_id}", "server", max_bytes=1024 * 1024)["meta"]["user_permissions"]
        if not isinstance(found, list) or any(not isinstance(item, str) for item in found):
            raise ValueError("Unexpected permission data")
        return found

    def servers(self):
        """Servers visible to this account. Start commands are reduced to facts, see ark_inventory."""
        result = []
        for page in range(1, 21):
            data = self.call(f"?page={page}", "server list", max_bytes=8 * 1024 * 1024)
            for item in data["data"]:
                item = item["attributes"]
                allocations = item.get("relationships", {}).get("allocations", {}).get("data", [])
                primary = next((x["attributes"] for x in allocations if x["attributes"].get("is_default")), {})
                memory = item.get("limits", {}).get("memory")
                command = expand_startup(item)
                mods, mods_hidden = startup_mods(command)
                auto = startup_variable(item, "AUTO_UPDATE")
                auto = None if auto is None else auto.strip() in ("", "1", "true")  # empty also updates in the usual images
                result.append({"identifier": item["identifier"], "uuid": item.get("uuid"), "name": str(item["name"]),
                               "node": item.get("node"), "ip": primary.get("ip"), "port": primary.get("port"),
                               "memory": memory if type(memory) is int and memory > 0 else None,
                               "suspended": bool(item.get("is_suspended")), "installing": bool(item.get("is_installing")),
                               "mods": mods, "mods_hidden": mods_hidden, "auto_update": auto,
                               "backup_limit": (item.get("feature_limits") or {}).get("backups"),
                               "transferring": bool(item.get("is_transferring")), "facts": startup_facts(command),
                               "overrides": startup_overrides(command), "exclusive": exclusive_join(expand_startup(item, spaces=True)),
                               "addresses": [x["attributes"]["ip"] for x in allocations if x["attributes"].get("ip")]})
            if page >= data.get("meta", {}).get("pagination", {}).get("total_pages", 1):
                break
        return result

    def startup(self, server_id):
        """(start command, {variable: (value, editable)}); needs the permission startup.read."""
        data = self.request(server_id, "startup", max_bytes=2 * 1024 * 1024)
        variables = {}
        for item in data["data"]:
            item = item["attributes"]
            value = item.get("default_value") if item.get("server_value") is None else item["server_value"]
            variables[str(item["env_variable"])] = (str(value or ""), bool(item.get("is_editable")))
        return str(data["meta"]["raw_startup_command"]), variables

    def set_variable(self, server_id, name, value):
        """Change one variable under Startup; needs the permission startup.update."""
        self.call(f"/servers/{server_id}/startup/variable", "startup/variable", {"key": name, "value": value}, method="PUT", max_bytes=2 * 1024 * 1024)

    def list_files(self, server_id, directory, *, timeout=15):
        query = urllib.parse.urlencode({"directory": "/" + directory.lstrip("/")})
        return self.request(server_id, "files/list?" + query, timeout=timeout, max_bytes=8 * 1024 * 1024)

    def file_contents(self, server_id, path, *, timeout=15, max_bytes):
        """Bytes of one text file; needs the permission file.read-content."""
        query = urllib.parse.urlencode({"file": "/" + path.lstrip("/")})
        return self.request(server_id, "files/contents?" + query, timeout=timeout, max_bytes=max_bytes, raw=True)

    def write_file(self, server_id, path, content, *, timeout=30):
        """Replace one file; needs the permission file.create."""
        query = urllib.parse.urlencode({"file": "/" + path.lstrip("/")})
        self.call(f"/servers/{server_id}/files/write?{query}", "files/write", content=bytes(content), timeout=timeout, raw=True, max_bytes=65536)

    def resources(self, server_id, *, timeout=15):
        return self.request(server_id, "resources", timeout=timeout)["attributes"]

    def state(self, server_id, *, timeout=15):
        return self.resources(server_id, timeout=timeout)["current_state"]

    def backups(self, server_id):
        found = []
        for page in range(1, 11):
            data = self.request(server_id, f"backups?per_page=50&page={page}", max_bytes=4 * 1024 * 1024)
            found += [item["attributes"] for item in data["data"]]
            if page >= data.get("meta", {}).get("pagination", {}).get("total_pages", 1):
                break
        return found

    def create_backup(self, server_id, name, ignored):
        return self.request(server_id, "backups", {"name": name, "ignored": ignored, "is_locked": False}, timeout=60)["attributes"]["uuid"]

    def delete_backup(self, server_id, uuid):
        self.call(f"/servers/{server_id}/backups/{uuid}", "backups/delete", timeout=60, method="DELETE")

    def lock_backup(self, server_id, uuid):
        """Switches the lock and returns the new state."""
        return bool(self.call(f"/servers/{server_id}/backups/{uuid}/lock", "backups/lock", {})["attributes"]["is_locked"])

    def backup_url(self, server_id, uuid):
        """A temporary address that contains its own key; never log it."""
        return self.call(f"/servers/{server_id}/backups/{uuid}/download", "backups/download")["attributes"]["url"]

    def restore_backup(self, server_id, uuid):
        # truncate would delete every file of the server first; never use it.
        self.call(f"/servers/{server_id}/backups/{uuid}/restore", "backups/restore", {"truncate": False}, timeout=120)

    def upload(self, server_id, name, stream, length, opener):
        """Stream one new file to the root of a server; needs the permission file.create."""
        url = self.request(server_id, "files/upload")["attributes"]["url"]  # contains its own key; never log it
        if urllib.parse.urlsplit(url).scheme != "https":
            raise RuntimeError("the upload address of the node does not use HTTPS")
        mark = secrets.token_hex(16)
        head = (f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: application/gzip\r\n\r\n').encode()
        tail = f"\r\n--{mark}--\r\n".encode()
        request = urllib.request.Request(url, data=Joined(head, stream, length, tail), method="POST", headers={
            "Content-Type": f"multipart/form-data; boundary={mark}", "Content-Length": str(len(head) + length + len(tail)), "User-Agent": USER_AGENT})
        try:
            opener(request, timeout=300).close()
        except urllib.error.HTTPError as exc:
            exc.close()
            raise RuntimeError("the node refused the file; it can be larger than the upload limit of Wings" if exc.code in (400, 413)
                               else f"the node refused the file (HTTP {exc.code})") from None
        except OSError as exc:
            raise RuntimeError(f"the file could not be sent to the node ({type(exc).__name__})") from None

    def decompress(self, server_id, name):
        self.request(server_id, "files/decompress", {"root": "/", "file": name}, timeout=900)

    def delete_files(self, server_id, names):
        """Only files in the root of the server; needs the permission file.delete."""
        self.request(server_id, "files/delete", {"root": "/", "files": names})

    def server_status(self, server_id):
        """None when normal, or for example restoring_backup."""
        return self.call(f"/servers/{server_id}", "server", max_bytes=1024 * 1024)["attributes"].get("status")

    def power_history(self, server_id, *, timeout=15):
        """Recent (event, time) of power actions and reinstalls; needs the permission activity.read."""
        query = urllib.parse.urlencode({"sort": "-timestamp", "per_page": 50, "filter[event]": "server:power.,reinstall"})
        data = self.request(server_id, "activity?" + query, timeout=timeout, max_bytes=2 * 1024 * 1024)["data"]
        return [(item["attributes"]["event"], datetime.datetime.fromisoformat(item["attributes"]["timestamp"]).timestamp()) for item in data]

    def power(self, server_id, signal):
        self.request(server_id, "power", {"signal": signal})

    def command(self, server_id, command):
        self.request(server_id, "command", {"command": command})


class Joined:
    """A file between two pieces of text, read as one stream of a known length."""

    def __init__(self, head, stream, length, tail):
        self.parts, self.left = [io.BytesIO(head), stream, io.BytesIO(tail)], [len(head), length, len(tail)]

    def read(self, amount=65536):
        while self.parts:
            if self.left[0]:
                block = self.parts[0].read(min(amount, self.left[0]) if amount >= 0 else self.left[0])
                if not block:
                    raise RuntimeError("the download from the storage ended too early")
                self.left[0] -= len(block)
                return block
            self.parts.pop(0)
            self.left.pop(0)
        return b""


# The names of weather events differ per map and were never documented by the makers of the game.
# A map ignores a name that it does not have, so every known form is sent.
CLEAR_WEATHER = (b"ce stoprain", b"ce stopfog", b"ce stop_rain", b"ce stop_fog", b'ce "stop rain"', b'ce "stop fog"')


class RconClient:
    """Fresh, private-network-only Source RCON session for each ASE SaveWorld."""
    def __init__(self, root, *, clock=time.monotonic):
        self.root = pathlib.Path(root)
        self.clock = clock

    @staticmethod
    def private_address(address):
        ip = ipaddress.ip_address(address.split("%")[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip.version == net.version and ip in net for net in RCON_PRIVATE_NETWORKS)

    def remaining(self, deadline):
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise TimeoutError("RCON deadline exceeded")
        return remaining

    def send(self, sock, request_id, packet_type, body, deadline):
        if b"\x00" in body or len(body) > 4096:
            raise ValueError("Invalid RCON packet body")
        payload = struct.pack("<ii", request_id, packet_type) + body + b"\x00\x00"
        sock.settimeout(self.remaining(deadline))
        sock.sendall(struct.pack("<i", len(payload)) + payload)

    def read_exact(self, sock, count, deadline):
        result = bytearray()
        while len(result) < count:
            sock.settimeout(self.remaining(deadline))
            chunk = sock.recv(count - len(result))
            if not chunk:
                raise ConnectionError("RCON disconnected before confirmation")
            result.extend(chunk)
        return bytes(result)

    def read_packet(self, sock, deadline):
        size = struct.unpack("<i", self.read_exact(sock, 4, deadline))[0]
        if not 10 <= size <= 65536:
            raise ValueError("Invalid RCON packet size")
        body = self.read_exact(sock, size, deadline)
        if body[-2:] != b"\x00\x00" or b"\x00" in body[8:-2]:
            raise ValueError("Malformed RCON packet")
        request_id, packet_type = struct.unpack("<ii", body[:8])
        return request_id, packet_type, body[8:-2]

    def save_world(self, name, spec, *, timeout=60):
        if spec.get("save_command", "saveworld").strip().casefold() != "saveworld":
            raise ValueError("ARK SE direct saves require the SaveWorld command")
        response = self._request(name, spec, b"SaveWorld", timeout=timeout)
        if response.strip().lower() != b"world saved":
            raise RuntimeError("ARK did not return the expected World Saved confirmation")

    def list_players(self, name, spec, *, timeout=5):
        return self._request(name, spec, b"ListPlayers", timeout=timeout)

    def broadcast(self, name, spec, seconds, *, timeout=5):
        if type(seconds) is not int or not 1 <= seconds <= 3600:
            raise ValueError("Invalid maintenance warning")
        minutes, rest = divmod(seconds, 60)
        when = f"{seconds} second{'s' if seconds != 1 else ''}" if rest or not minutes else f"{minutes} minute{'s' if minutes != 1 else ''}"
        command = f"Broadcast Server maintenance in {when}.".encode("ascii")
        self._request(name, spec, command, timeout=timeout, allow_empty=True)

    def chat_to(self, name, spec, player, message, *, timeout=5):
        """A message for one player, by Steam or Epic ID."""
        if not re.fullmatch(r"\d{17,19}", player):
            raise ValueError("Invalid player ID")
        self._request(name, spec, f'ServerChatTo "{player}" '.encode("ascii") + announcement_text(message).encode("ascii"), timeout=timeout, allow_empty=True)

    def make_day(self, name, spec, *, timeout=5):
        """Morning, then an attempt to stop rain and fog. Returns [(command, answer or error)] of the attempt."""
        self._request(name, spec, b"SetTimeOfDay 08:00", timeout=timeout, allow_empty=True)
        answers = []
        for command in CLEAR_WEATHER:
            try:
                answer = self._request(name, spec, command, timeout=timeout, allow_empty=True).decode("utf-8", "replace")
            except (RuntimeError, ValueError) as exc:
                answer = str(exc)
            answers.append((command.decode(), " ".join("".join(char for char in answer if char.isprintable() or char.isspace()).split())[:80]))
        return answers

    def announce(self, name, spec, message, *, timeout=5):
        # Validated again here: this is the only caller-supplied text sent over RCON.
        command = b"Broadcast " + announcement_text(message).encode("ascii")
        self._request(name, spec, command, timeout=timeout, allow_empty=True)

    def _request(self, name, spec, command, *, timeout, allow_empty=False):
        # Only callers above may send known ARK commands. Fresh auth per request.
        if not valid_name(name) or not spec.get("rcon_host") or not spec.get("rcon_port"):
            raise ValueError("RCON endpoint missing; configure rcon_host and rcon_port")
        try:
            password = (self.root / f"rcon.{name}.key").read_bytes().rstrip(b"\r\n")
        except OSError:
            raise RuntimeError(f"secrets/rcon.{name}.key is missing or unreadable; run setup") from None
        if not password.strip():
            raise RuntimeError(f"secrets/rcon.{name}.key is empty; run setup")
        if not password or b"\x00" in password or b"\r" in password or b"\n" in password or len(password) > 4096:
            raise ValueError("Invalid RCON key file")
        deadline = self.clock() + timeout
        host, port = spec["rcon_host"], spec["rcon_port"]
        try:
            resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            if not resolved or not all(self.private_address(addr[4][0]) for addr in resolved):
                raise ValueError("RCON must resolve only to private-network addresses")
            family, kind, proto, _, addr = resolved[0]
            with socket.socket(family, kind, proto) as sock:
                sock.settimeout(self.remaining(deadline))
                sock.connect(addr)
                self.send(sock, 1, 3, password, deadline)
                # Source RCON may send an empty type-0 packet before auth response.
                for _ in range(4):
                    rid, response_type, response = self.read_packet(sock, deadline)
                    if rid == -1:
                        raise RuntimeError("RCON authentication rejected")
                    if rid != 1:
                        raise ValueError("Unexpected RCON authentication response ID")
                    if response_type == 2 and not response:
                        break
                    if response_type != 0 or response:
                        raise ValueError("Unexpected RCON authentication packet")
                else:
                    raise RuntimeError("No RCON authentication confirmation")
                self.send(sock, 2, 2, command, deadline)
                for _ in range(4):
                    rid, response_type, response = self.read_packet(sock, deadline)
                    if rid != 2 or response_type != 0:
                        raise ValueError("Unexpected RCON command response")
                    if response.strip() or allow_empty:
                        return response
                raise RuntimeError("Empty RCON command response; command unconfirmed")
        except OSError:
            raise RuntimeError("RCON connection failed, timed out or closed; command unconfirmed") from None


def valid_name(name):
    return isinstance(name, str) and bool(re.fullmatch(r"[a-z0-9_-]+", name)) and name != "all"


def validate_endpoint(spec, prefix):
    host, port = spec.get(prefix + "_host"), spec.get(prefix + "_port")
    if host is None and port is None:
        return
    if not isinstance(host, str) or not host or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError(f"{prefix}_host and {prefix}_port must be a host and port (1–65535)")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(
                re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                for label in host.rstrip(".").split(".")):
            raise ValueError(f"Invalid {prefix}_host")


HEALTH_DEFAULTS = {
    "enabled": False,
    "poll_interval_seconds": 30,
    "api_timeout_seconds": 10,
    "query_timeout_seconds": 3,
    "startup_grace_seconds": 300,
    "failure_threshold": 3,
    "recovery_threshold": 2,
    "max_backoff_seconds": 120,
    "stale_after_seconds": 180,
}


def health_settings(data):
    overrides = data.get("health", {})
    if not isinstance(overrides, dict) or set(overrides) - set(HEALTH_DEFAULTS):
        raise ValueError("Invalid health configuration")
    settings = {**HEALTH_DEFAULTS, **overrides}
    if type(settings["enabled"]) is not bool:
        raise ValueError("health.enabled must be a boolean")
    for key, low, high in (
        ("poll_interval_seconds", 5, 600), ("api_timeout_seconds", 1, 30),
        ("query_timeout_seconds", 1, 15), ("startup_grace_seconds", 15, 1800),
        ("failure_threshold", 1, 20), ("recovery_threshold", 1, 20),
        ("max_backoff_seconds", 5, 1800), ("stale_after_seconds", 10, 3600),
    ):
        value = settings[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"health.{key} must be an integer from {low} to {high}")
    if settings["max_backoff_seconds"] < settings["poll_interval_seconds"]:
        raise ValueError("health.max_backoff_seconds must be at least poll_interval_seconds")
    if settings["stale_after_seconds"] <= settings["max_backoff_seconds"]:
        raise ValueError("health.stale_after_seconds must exceed max_backoff_seconds")
    return settings


def validate_config(data):
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a JSON object")
    if type(data.get("enabled", False)) is not bool:
        raise ValueError("enabled must be a boolean")
    if type(data.get("autostart", True)) is not bool:
        raise ValueError("autostart must be a boolean")
    for key, default, low, high in (
        ("save_wait_seconds", 15, 1, 120),
        ("rcon_timeout_seconds", 60, 1, 180),
        ("stop_timeout_seconds", 180, 15, 900),
        ("max_parallel", 4, 1, 20),
    ):
        value = data.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} must be an integer from {low} to {high}")
    if not isinstance(data.get("panel_url"), str):
        raise ValueError("panel_url is required")
    maps = data.get("servers")
    if not isinstance(maps, dict):
        raise ValueError("servers must be an object")
    ids = set()
    for name, spec in maps.items():
        if not valid_name(name):
            raise ValueError(f"Invalid server alias: {name}")
        if not isinstance(spec, dict):
            raise ValueError(f"{name}: expected an object")
        sid = spec.get("id")
        if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{8}", sid) or sid in ids:
            raise ValueError(f"{name}: invalid or duplicate short server ID")
        ids.add(sid)
        if type(spec.get("enabled", True)) is not bool:
            raise ValueError(f"{name}: enabled must be a boolean")
        for prefix in ("query", "rcon"):
            validate_endpoint(spec, prefix)
        command = spec.get("save_command", "saveworld")
        if not isinstance(command, str) or not command.strip() or "\n" in command or "\r" in command:
            raise ValueError(f"{name}: save_command must be a non-empty single-line game command")
        read_mode(spec)
        if restart_mode(spec) == "on" and not (isinstance(data.get("health"), dict) and data["health"].get("enabled") is True):
            raise ValueError(f"{name}: crash_restart needs health.enabled=true")
        if sleep_minutes(spec) is not None and not (player_settings(data)["enabled"] and spec.get("rcon_host") and health_settings(data)["enabled"]):
            raise ValueError(f"{name}: sleep_after_minutes needs players.enabled, health.enabled and RCON")
        verification = verification_settings(spec)
        if verification["enabled"] and verification["method"] == "bridge" and not (backup_settings(data)["enabled"] and backup_settings(data)["method"] == "bridge"):
            raise ValueError(f"{name}: bridge verification requires backup.enabled")
    health_settings(data)
    player_settings(data)
    backup_settings(data)
    discord_settings(data)
    bot_settings(data)
    update_check_enabled(data)
    mod_check_enabled(data)
    game_check_enabled(data)
    list_settings(data)
    discovery_enabled(data)
    groups = data.get("groups", {})
    if not isinstance(groups, dict):
        raise ValueError("groups must be an object")
    for group, members in groups.items():
        if not valid_name(group) or group in maps:
            raise ValueError("Invalid group name or collision with map alias")
        if (not isinstance(members, list) or not members or
                any(not isinstance(member, str) or member not in maps for member in members)
                or len(members) != len(set(members))):
            raise ValueError(f"{group}: group must contain unique existing map aliases")
    schedule_settings(data)
    return data


class StartBlocked(Exception):
    """This map must not start; trying again does not help."""


class Controller:
    def __init__(self, config, api, *, rcon=None, sleep=time.sleep, clock=time.monotonic, wall=time.time, log=print, journal=None):
        self.config = validate_config(config)
        self.servers = config["servers"]
        self.enabled = config.get("enabled", False)
        self.api = api
        self.rcon = rcon if rcon is not None else RconClient(ROOT / "secrets")
        self.sleep = sleep
        self.clock = clock
        self.wall = wall
        self.log = log
        self.event_sink = None
        self.players = PlayerAwareness(self)
        self.backup = BackupMethod(self, BackupClient(self, ROOT / "secrets", atomic_write), PanelBackups(self, clock=clock, sleep=sleep))
        self.save_verifier = SaveVerifier(self)
        self.lock = threading.RLock()
        self.manual_maintenance_pending = False
        self.update_available = None
        self.update_until = None
        self.journal = journal if journal is not None else Journal(wall=wall, say=self.say)
        self.active = None  # what is running now, for display
        self.before_start = None  # set by the settings editor
        self.operation = None  # (journal id, action, source) while the operation lock is held
        self.intent_lock = threading.Lock()
        self.intents = {}
        self.intent_version = 0
        self.intent_revisions = {}

    def record_intent(self, name, desired):
        # Worker threads run while the caller owns the operation lock.
        with self.intent_lock:
            self.intent_version += 1
            sid = self.sid(name)
            self.intents[sid] = (desired, self.clock())
            self.intent_revisions[sid] = self.intent_version
        _, action, source = self.operation or (None, None, None)
        if desired == "online":
            self.journal.remember(sid, "online")
        elif action == "stop":
            # A restart keeps its earlier wish: the offline part is only temporary.
            self.remember_stop(sid, source)

    def remember_stop(self, sid, source):
        if source != "shutdown":
            self.journal.remember(sid, "offline")
        elif self.journal.desired().get(sid) != "offline":  # stopped on purpose earlier: keep that
            self.journal.remember(sid, "resume")

    def adopt_start(self, name):
        """Somebody else started a map that was stopped on purpose: from now on it should be online.

        The revision stays the same, so maintenance that already waits is not cancelled by this.
        """
        sid = self.sid(name)
        with self.intent_lock:
            self.intent_version += 1
            self.intents[sid] = ("online", self.clock())
        self.journal.remember(sid, "online")

    def asleep(self, name):
        """True when this map is offline because nobody played on it."""
        return self.journal.desired().get(self.sid(name)) == "offline" and self.journal.last_power(name) == ("sleep", "stop")

    def signal(self, name, signal):
        operation = self.operation[0] if self.operation else None
        self.journal.signal(operation, name, signal, "sending")
        try:
            self.api.power(self.sid(name), signal)
        except Exception:
            self.journal.signal(operation, name, signal, "unconfirmed")
            raise
        self.journal.signal(operation, name, signal, "accepted")

    def intent_snapshot(self):
        with self.intent_lock:
            return self.intent_version, self.intents.copy()

    def map_intent_versions(self, names):
        with self.intent_lock:
            return {self.sid(name): self.intent_revisions.get(self.sid(name), 0) for name in names}

    def update_pending(self):
        return self.update_until is not None and self.clock() < self.update_until

    def reserved(self):
        """True while no new operation may start: a countdown or a prepared update."""
        return self.manual_maintenance_pending or self.update_pending()

    def prepare_update(self, *, scheduled=lambda: False):
        """Let the next controller shutdown leave every map running."""
        with self.lock:
            if not self.enabled:
                self.say("Read-only mode: stopping the controller never stops maps. No preparation needed.")
                return False
            if self.manual_maintenance_pending or scheduled():
                raise ValueError("Maintenance is pending; wait, cancel it or disable the schedule first")
            self.update_until = self.clock() + UPDATE_WINDOW_SECONDS
            self.say(f"UPDATE PREPARED for {UPDATE_WINDOW_SECONDS // 60} minutes: stop, restart or reinstall the controller now. "
                     "All maps keep their current state. Other actions are blocked; use update cancel to undo.")
            self.emit("update_prepared", maps=list(self.servers), seconds=UPDATE_WINDOW_SECONDS)
            return True

    def cancel_update(self):
        with self.lock:
            if not self.update_pending():
                self.say("No prepared update.")
                return False
            self.update_until = None
            self.say("Update preparation cancelled. Stopping the controller stops the maps again.")
            self.emit("update_cancelled", maps=list(self.servers))
            return True

    def expire_update(self):
        """Announce expiry once. The deadline itself needs no timer."""
        with self.lock:
            if self.update_until is None or self.update_pending():
                return
            self.update_until = None
            self.say("Update preparation expired. Stopping the controller stops the maps again.")
            self.emit("update_expired", maps=list(self.servers))

    def say(self, message):
        self.log(message)

    def emit(self, kind, **data):
        operation = data.pop("operation", self.operation[0] if self.operation else None)
        payload = {"kind": kind, "at": datetime.datetime.fromtimestamp(self.wall(), datetime.timezone.utc).isoformat(), **({"user": actor()} if actor() else {}), **data}
        self.say(("HEALTH_EVENT " if kind.startswith("health_") else "CONTROLLER_EVENT ") + json.dumps(payload, sort_keys=True))
        # Health, schedules and updates run beside an operation; do not link them to it.
        beside = kind.startswith(("health_", "schedule_", "update_", "web_"))
        self.journal.event(payload, event_severity(kind), None if beside else operation)
        if self.event_sink:
            try:
                self.event_sink(payload)
            except Exception:
                self.say("Notification dispatch failed.")

    def sid(self, name):
        return self.servers[name]["id"]

    def state(self, name):
        return self.api.state(self.sid(name))

    def parallel(self, fn, names):
        names = list(names)
        if not names:
            return True, {}
        errors = False
        results = {}
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(self.config.get("max_parallel", 4), len(names))) as pool:
            jobs = {pool.submit(fn, name): name for name in names}
            for job in concurrent.futures.as_completed(jobs):
                name = jobs[job]
                try:
                    results[name] = job.result()
                except Exception as exc:
                    self.say(f"{name}: ERROR: {exc}")
                    errors = True
        return not errors, results

    def wait_offline(self, name):
        deadline = self.clock() + self.config.get("stop_timeout_seconds", 180)
        while self.clock() < deadline:
            remaining = deadline - self.clock()
            try:
                current = self.api.state(self.sid(name), timeout=min(15, remaining))
            except (RuntimeError, OSError, ValueError, KeyError):
                self.say(f"{name}: offline state check unavailable; retrying within stop timeout.")
            else:
                if current == "offline" and self.clock() < deadline:
                    self.say(f"{name}: offline")
                    return
            remaining = deadline - self.clock()
            if remaining > 0:
                self.sleep(min(3, remaining))
        raise RuntimeError("Timed out waiting for confirmed offline state; map state may be unknown")

    def start_one(self, name):
        # Recheck state before every attempt: a failed response does not prove
        # that the panel rejected the start request.
        for attempt in range(1, START_ATTEMPTS + 1):
            try:
                current = self.state(name)
                if current != "stopping":
                    self.start_from(name, current)
                    return
            except (RuntimeError, OSError, ValueError, KeyError):
                if attempt == START_ATTEMPTS:
                    raise
                self.say(f"{name}: start attempt {attempt} of {START_ATTEMPTS} failed; rechecking state before retrying.")
                self.sleep(START_RETRY_SECONDS)
            else:
                self.wait_offline(name)
        raise RuntimeError("Start not confirmed; map repeatedly reported stopping")

    def start_from(self, name, current):
        if current in ("running", "starting"):
            self.record_intent(name, "online")
            self.say(f"{name}: already {current}")
        elif current == "offline":
            if self.journal.held(self.sid(name)):
                self.emit("map_start_blocked", map=name, reason="the last restore did not finish")
                if self.journal.unreadable:
                    raise StartBlocked("NOT STARTED: the data folder of the controller cannot be read, so an unfinished restore could be missed. Repair the folder and restart the controller")
                raise StartBlocked(f"NOT STARTED: the last restore did not finish, so the world can be incomplete. Restore a backup, or check the world and type backup accept {name}")
            if self.before_start:
                self.before_start(name)  # raises when the map must not start
            self.signal(name, "start")
            self.record_intent(name, "online")
            self.say(f"{name}: start accepted (use status to check readiness)")
        else:
            raise RuntimeError(f"Unexpected state: {current}")

    def save_one(self, name):
        if self.state(name) != "running":
            raise RuntimeError("Not running; cannot save")
        spec = self.servers[name]
        return self.save_verifier.execute(name, spec, lambda: self.rcon.save_world(
            name, spec, timeout=self.config.get("rcon_timeout_seconds", 60)))

    def prepare_stop(self, name):
        current = self.state(name)
        if current not in ("running", "offline", "stopping"):
            raise RuntimeError(f"Cannot safely save while state is {current}")
        return current

    def stop_after_save(self, name, previous):
        current = self.state(name)
        if current == "offline":
            self.record_intent(name, "offline")
            self.say(f"{name}: already offline")
            return
        if current == "stopping":
            self.record_intent(name, "offline")
            self.wait_offline(name)
            return
        if previous != "running" or current != "running":
            raise RuntimeError(f"State changed from {previous} to {current}; refusing unsafe stop")
        self.signal(name, "stop")
        self.record_intent(name, "offline")
        self.say(f"{name}: graceful stop accepted")
        self.wait_offline(name)

    def stop_group(self, names, *, force_players=False):
        self.say("Pre-stop save phase: checking all selected servers.")
        ok, states = self.parallel(self.prepare_stop, names)
        if not ok:
            self.say("STOP ABORTED: preflight failed. No new stop signals sent.")
            return False
        running = [name for name in names if states[name] == "running"]
        if running:
            if not self.players.allow(running, forced=force_players):
                return False
            save_started = self.wall()
            ok, saves = self.parallel(self.save_one, running)
            if not ok:
                self.say("STOP ABORTED: a save command failed. No new stop signals sent.")
                return False
            delay = self.config.get("save_wait_seconds", 15)
            self.say(f"Waiting {delay}s after confirmed SaveWorld.")
            self.sleep(delay)
            settings = backup_settings(self.config)
            if settings["enabled"] and settings["policy"] != "off":
                verified = self.backup.snapshot(running, fresh_after=backup_freshness(running, saves, save_started))
                if not verified and settings["policy"] == "required":
                    self.say("STOP ABORTED: required backup failed.")
                    return False
            if not self.players.allow(running, forced=force_players):
                return False
            if settings["enabled"] and settings["policy"] != "off":
                self.say("Final confirmed SaveWorld after backup; no backup delay before stopping.")
                ok, _ = self.parallel(self.save_one, running)
                if not ok:
                    self.say("STOP ABORTED: final save failed. No new stop signals sent.")
                    return False
                if not self.players.allow(running, forced=force_players):
                    return False
        ok, _ = self.parallel(lambda name: self.stop_after_save(name, states[name]), names)
        return ok

    def selected(self, target, *, include_disabled=False):
        if target == "all":
            names = list(self.servers)
        elif target in self.servers:
            names = [target]
        elif target in self.config.get("groups", {}):
            names = list(self.config["groups"][target])
        else:
            raise ValueError("Unknown map or group")
        return [name for name in names if include_disabled or self.servers[name].get("enabled", True)]

    def run_target(self, cmd, target, *, force_players=False, source="console"):
        # Resolve the roster and execute under the same lock. No config edits
        # can race the operation, including future scheduler invocations.
        with self.lock:
            names = self.selected(target, include_disabled=(cmd == "status"))
            if not names:
                self.say("No eligible maps selected.")
                return False
            return self.run(cmd, names, force_players=force_players, source=source)

    def run(self, cmd, names, *, force_players=False, source="console"):
        """Source is a fixed audit label: console, web, scheduler, autostart, recovery, sleep, discord or shutdown."""
        with self.lock:
            names, operation = list(names), None
            if cmd != "status" and self.update_pending():
                self.say("Action blocked: controller update prepared; use update cancel first.")
                ok = False
            elif cmd != "status" and self.manual_maintenance_pending:
                self.say("Action blocked: delayed maintenance pending; use maintenance cancel first.")
                ok = False
            elif cmd == "status":
                ok = self._run(cmd, names)
            elif source in ("scheduler", "recovery", "sleep") and self.journal.failed:
                self.say("Action blocked: automatic actions need the operation journal.")
                ok = False
            else:
                ok, operation = self.recorded(cmd, names, force_players=force_players, source=source)
            if cmd != "status":
                self.emit("operation_completed" if ok else "operation_failed", action=cmd, maps=names, source=source, operation=operation,
                          **({"mode": "forced"} if force_players else {}),
                          reason=f"{'forced ' if force_players else ''}{cmd} {'completed (accepted where asynchronous)' if ok else 'failed or refused'}")
            return ok

    def recorded(self, cmd, names, *, force_players, source):
        operation = self.journal.begin(cmd, names, source)
        self.operation = (operation, cmd, source)
        self.active = {"action": cmd, "maps": list(names), "source": source, "started": self.wall()}
        ok = False
        try:
            ok = self._run(cmd, names, force_players=force_players, source=source)
            return ok, operation
        finally:
            self.operation = self.active = None
            self.journal.finish(operation, "completed" if ok else "failed")

    def restart_failed(self, names, reason, source):
        """Restart intent is online; health must not hide an unfinished restart."""
        if not names:
            return
        for name in names:
            self.record_intent(name, "online")
        self.emit("restart_failed", maps=names, reason=reason, source=source)

    def announce(self, names, message, *, source="console"):
        """Show a message to players on running maps. Never changes game or power state."""
        text = announcement_text(message)
        with self.lock:
            if not self.enabled:
                self.say("TEST MODE: message not sent. Configure enabled=true and reload to activate.")
                return False
            names = [name for name in names if self.servers[name].get("enabled", True)]
            ok, states = self.parallel(self.state, names)
            running = [name for name in names if states.get(name) == "running"]
            if not running:
                self.say("Message not sent: no selected map is confirmed running.")
                self.emit("announcement_failed", maps=names, source=source, reason="no map confirmed running")
                return False
            timeout = player_settings(self.config)["timeout_seconds"]
            _, sent = self.parallel(lambda name: self.rcon.announce(name, self.servers[name], text, timeout=timeout), running)
            delivered = [name for name in running if name in sent]
            failed = [name for name in names if name not in sent and states.get(name) != "offline"]
            if delivered:
                self.say(f"Message accepted by {', '.join(delivered)}: {text}")
                self.emit("announcement_sent", maps=delivered, source=source)
            if failed:
                self.emit("announcement_failed", maps=failed, source=source, reason="message not confirmed")
            return ok and not failed

    def make_day(self, names, *, source="console"):
        """Set the time to morning on running maps and try to stop rain and fog. Never changes power state."""
        with self.lock:
            if not self.enabled:
                self.say("TEST MODE: action blocked. Configure enabled=true and reload to activate.")
                return False
            names = [name for name in names if self.servers[name].get("enabled", True)]
            ok, states = self.parallel(self.state, names)
            running = [name for name in names if states.get(name) == "running"]
            if not running:
                self.say("Time not changed: no selected map is confirmed running.")
                return False
            _, answers = self.parallel(lambda name: self.rcon.make_day(name, self.servers[name]), running)
            done, failed = [name for name in running if name in answers], [name for name in running if name not in answers]
            for name in done:
                self.say(f"{name}: time set to 08:00. Weather: " + "; ".join(f"{command}: {answer or 'no answer'}" for command, answer in answers[name]))
            if done:
                self.emit("day_set", maps=done, source=source)
            if failed:
                self.emit("day_failed", maps=failed, source=source)
            return ok and not failed

    def _run(self, cmd, names, *, force_players=False, source="console"):
        if not names or any(name not in self.servers for name in names):
            raise ValueError("Unknown or empty server selection")
        if cmd == "status":
            return self.parallel(lambda name: self.say(f"{name}: {self.state(name)}"), names)[0]
        if any(not self.servers[name].get("enabled", True) for name in names):
            self.say("Action blocked: selection includes disabled maps.")
            return False
        if not self.enabled:
            self.say("TEST MODE: action blocked. Configure enabled=true and reload to activate.")
            return False
        if cmd == "stop":
            return self.stop_group(names, force_players=force_players)
        if cmd == "restart":
            held = [name for name in names if self.journal.held(self.sid(name))]
            if held:
                self.say(f"RESTART REFUSED: the last restore of {', '.join(held)} did not finish. Restore a backup, or check the world and type backup accept MAP.")
                return False
            settings = backup_settings(self.config)
            roster = list(self.servers)
            if settings["coordinated_restart"]:
                # Include disabled/already-offline peers in the archive, not in power actions.
                peers = [name for name in roster if name not in names]
                ok, states = self.parallel(self.state, peers)
                if not ok or any(state != "offline" for state in states.values()):
                    self.say("RESTART ABORTED: coordinated backup requires every unselected map to be confirmed offline. No new stop signals sent.")
                    self.emit("backup_failed", maps=roster, mode="coordinated", reason="unselected map not confirmed offline")
                    return False
            before = self.intent_snapshot()[1]
            if not self.stop_group(names, force_players=force_players):
                after = self.intent_snapshot()[1]
                affected = [name for name in names if after.get(self.sid(name)) != before.get(self.sid(name))
                            and after.get(self.sid(name), (None,))[0] == "offline"]
                self.say("RESTART ABORTED: pre-save or shutdown failed. No start signals sent; check maps that may be offline or stopping.")
                self.restart_failed(affected, "shutdown attempted; maps may remain offline or stopping; manual recovery required", source)
                return False
            if settings["coordinated_restart"]:
                if not self.backup.snapshot(roster, mode="coordinated", include_cluster=True):
                    self.say("RESTART ABORTED: coordinated offline backup failed. Maps remain offline.")
                    self.restart_failed(names, "coordinated backup failed; maps remain offline; manual recovery required", source)
                    return False
            ok, started = self.parallel(self.start_one, names)
            if not ok:
                self.say("RESTART INCOMPLETE: start failed for one or more maps; check maps that may be offline.")
                self.restart_failed([name for name in names if name not in started],
                                    "start failed; maps may remain offline; manual recovery required", source)
            return ok
        if cmd == "backup":
            settings = backup_settings(self.config)
            if not settings["enabled"]:
                self.say("Backups are off; see the guide Backups.")
                return False
            ok, states = self.parallel(self.prepare_stop, names)
            if not ok or any(state == "stopping" for state in states.values()):
                return False
            running = [name for name in names if states[name] == "running"]
            started = self.wall()
            saves = {}
            if running:
                ok, saves = self.parallel(self.save_one, running)
                if not ok:
                    return False
                self.sleep(self.config.get("save_wait_seconds", 15))
            return self.backup.snapshot(names, fresh_after=backup_freshness(running, saves, started),
                                        include_cluster=set(names) == set(self.servers))
        if cmd in ("start", "save"):
            return self.parallel(self.start_one if cmd == "start" else self.save_one, names)[0]
        raise ValueError("Unknown command")




A2S_HEADER = b"\xff\xff\xff\xff"
A2S_REQUEST = A2S_HEADER + b"TSource Engine Query\x00"


def parse_a2s_info(packet):
    """Parse only the fixed Source info prefix; never report unverified player counts."""
    if len(packet) < 6 or packet[:5] != A2S_HEADER + b"I":
        raise ValueError("Unsupported or malformed A2S_INFO reply")
    pos = 6  # header, message type, protocol version
    # Name, map, folder, game. Do not retain externally supplied strings.
    for _ in range(4):
        pos = packet.index(b"\x00", pos) + 1
    # App ID (2 bytes), players, max players, bots, type, OS, visibility, VAC.
    if len(packet) < pos + 9 or b"\x00" not in packet[pos + 9:]:
        raise ValueError("Truncated A2S_INFO reply")
    return {"players": packet[pos + 2], "max_players": packet[pos + 3]}


def a2s_probe(host, port, timeout, *, clock=time.monotonic):
    """Bounded single-datagram A2S_INFO, including one challenge exchange.

    Split/compressed replies are deliberately unknown until supported.
    """
    deadline = clock() + timeout
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)
    if not addresses:
        raise OSError("No query address")
    family, kind, proto, _, address = addresses[0]
    with socket.socket(family, kind, proto) as sock:
        sock.connect(address)
        def exchange(request):
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError("Query timeout")
            sock.settimeout(remaining)
            sock.send(request)
            return sock.recv(65535)
        packet = exchange(A2S_REQUEST)
        if packet[:5] == A2S_HEADER + b"A":
            if len(packet) != 9:
                raise ValueError("Malformed A2S challenge")
            packet = exchange(A2S_REQUEST + packet[5:])
        return parse_a2s_info(packet)


def metric(value):
    return value if (type(value) is int and value >= 0) or (type(value) is float and math.isfinite(value) and value >= 0) else None


class HealthMonitor:
    """Read-only polling; the controller remains the sole power coordinator."""
    BAD = {"unknown", "unreachable", "degraded", "unexpected-offline"}
    GOOD = {"ready", "running-unverified"}

    def __init__(self, ctl, *, probe=a2s_probe, clock=None, wall=time.time, event=None):
        self.ctl = ctl
        self.probe = probe
        self.clock = clock or ctl.clock
        self.wall = wall
        self.event = event or (lambda payload: ctl.say("HEALTH_EVENT " + json.dumps(payload, sort_keys=True)))
        self.records = {}
        self.lock = threading.Lock()
        self.poll_lock = threading.Lock()
        self.after_poll = None  # set by crash recovery
        self.on_players = None  # set by player activity
        self.stop_event = threading.Event()
        self.thread = None

    def now_iso(self):
        return datetime.datetime.fromtimestamp(self.wall(), datetime.timezone.utc).isoformat()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.loop, name="ark-health", daemon=True)
            self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)

    def loop(self):
        # A low-frequency idle tick lets validated runtime reloads enable/disable monitoring.
        while not self.stop_event.is_set():
            try:
                self.poll_once()
                if self.after_poll:
                    self.after_poll()
            except Exception:
                self.ctl.say("Health monitor cycle failed; retrying.")
            self.stop_event.wait(1)

    def poll_once(self):
        if not self.poll_lock.acquire(blocking=False):
            return
        try:
            self._poll_once()
        finally:
            self.poll_lock.release()

    def _poll_once(self):
        # Do not delay a power operation, or hold the lock during network I/O.
        if not self.ctl.lock.acquire(blocking=False):
            return
        try:
            config = copy.deepcopy(self.ctl.config)
            intent_version, intents = self.ctl.intent_snapshot()
        finally:
            self.ctl.lock.release()
        settings = health_settings(config)
        if not settings["enabled"]:
            with self.lock:
                self.records.clear()
            return
        now = self.clock()
        with self.lock:
            self.records = {name: record for name, record in self.records.items()
                            if name in config["servers"] and record["spec"] == config["servers"][name] and record["settings"] == settings}
            previous = copy.deepcopy(self.records)
        for name, spec in config["servers"].items():
            if self.stop_event.is_set():
                break
            before = previous.get(name, {})
            intent = intents.get(spec["id"])
            if before.get("intent") == intent and now < before.get("next_poll", 0):
                continue
            sample = self.sample(name, spec, settings, before, intent)
            if self.stop_event.is_set():
                return
            # Discard observations if a roster/power mutation took place in flight.
            # Commit records under the operation lock; emit events outside it.
            if not self.ctl.lock.acquire(blocking=False):
                return
            try:
                current_version, _ = self.ctl.intent_snapshot()
                if self.ctl.config != config or current_version != intent_version:
                    return
                adopted = self.started_elsewhere(spec, before, intent, sample)
                if adopted:
                    self.ctl.adopt_start(name)  # the next poll judges the map again
                else:
                    with self.lock:
                        events = self.record(name, spec, settings, before, intent, sample)
            finally:
                self.ctl.lock.release()
            if adopted:
                self.ctl.say(f"{name}: started outside this controller; it is now expected to stay online.")
                self.ctl.emit("map_started_outside", map=name)
                return
            for payload in events:
                try:
                    self.event(payload)
                except Exception:
                    self.ctl.say("Health event delivery failed.")

    @staticmethod
    def started_elsewhere(spec, before, intent, sample):
        """True when the map was really offline after our stop. Without that, the stop itself may be stuck."""
        return (spec.get("enabled", True) and bool(intent) and intent[0] == "offline" and before.get("intent") == intent
                and before.get("last_known_panel_state") == "offline" and sample["panel_state"] in ("starting", "running"))

    def count(self, name, spec, before, out):
        """Player count for display only. Every stop still asks the game again."""
        if not player_settings(self.ctl.config)["enabled"] or not spec.get("rcon_host"):
            return
        last = before.get("players_time")
        if last is not None and self.clock() - last < PLAYER_COUNT_SECONDS:
            out.update({key: before.get(key) for key in ("players", "players_time", "players_at")})
            return
        try:
            reply = self.ctl.rcon.list_players(name, spec, timeout=PLAYER_COUNT_TIMEOUT)
            found = count_players(reply)
        except Exception:
            reply = found = None
        if reply and self.on_players:
            try:
                self.on_players(name, reply)
            except Exception as exc:
                self.ctl.say(f"{name}: player activity not stored ({type(exc).__name__}).")
        out.update(players=found, players_time=self.clock(), players_at=self.now_iso())

    def sample(self, name, spec, settings, before, intent):
        now = self.clock()
        desired, requested = intent or ("unknown", None)
        out = {"panel_state": "unknown", "expected": desired, "metrics": {}, "query": "not-checked",
               "last_api_success": before.get("last_api_success"), "observed_since": before.get("observed_since"),
               "last_known_panel_state": before.get("last_known_panel_state"),
               "ever_ready": before.get("ever_ready", False), "transition_since": before.get("transition_since", now), "sample_time": now, "sample_at": self.now_iso()}
        def finish(status, reason):
            out.update(status=status, reason=reason, sample_time=self.clock(), sample_at=self.now_iso())
            return out
        try:
            attrs = self.ctl.api.resources(spec["id"], timeout=settings["api_timeout_seconds"])
            if not isinstance(attrs, dict) or attrs.get("current_state") not in STATES:
                raise ValueError("invalid resource response")
            state = attrs["current_state"]
        except Exception:
            return finish("disabled" if not spec.get("enabled", True) else "unknown", "panel resource query failed")
        out["panel_state"] = state
        out["last_known_panel_state"] = state
        out["last_api_success"] = self.now_iso()
        resources = attrs.get("resources")
        if isinstance(resources, dict):
            out["metrics"] = {key: metric(resources.get(key)) for key in
                              ("cpu_absolute", "memory_bytes", "disk_bytes", "uptime")}
        if state in ("starting", "running"):
            earlier, uptime, last = before.get("last_known_panel_state"), out["metrics"].get("uptime"), before.get("metrics", {}).get("uptime")
            # A restart in the panel can be over between two samples, so offline is never seen.
            again = earlier == "running" and state == "starting" or uptime is not None and last is not None and uptime < last
            if earlier not in ("starting", "running") or again or out["observed_since"] is None or before.get("intent") != intent:
                out["observed_since"] = now
                out["ever_ready"] = False
            else:
                out["ever_ready"] = before.get("ever_ready", False)
        else:
            out["observed_since"] = None
            out["ever_ready"] = False
        if not spec.get("enabled", True):
            return finish("disabled", "map excluded from management")
        grace = settings["startup_grace_seconds"]
        intent_age = now - requested if requested is not None else None
        if state == "offline":
            if desired == "online":
                if (intent_age is not None and intent_age < grace
                        and not (before.get("ever_ready") and before.get("intent") == intent)
                        and not (before.get("status") == "unexpected-offline" and before.get("intent") == intent)):
                    return finish("starting", "start requested; waiting for container")
                return finish("unexpected-offline", "controller expected map online")
            return finish("offline" if desired == "offline" else "offline-unclassified",
                          "controller requested offline" if desired == "offline" else "no recorded power intent")
        if state == "stopping":
            first = before.get("transition_since", now) if before.get("last_known_panel_state") == "stopping" else now
            out["transition_since"] = first
            if now - first >= grace:
                return finish("degraded", "container has not finished stopping")
            return finish("stopping", "panel reports stopping")
        if desired == "offline":
            if intent_age is not None and intent_age < grace:
                return finish("stopping", "stop requested; waiting for container")
            return finish("degraded", "controller expected map offline")
        if state == "starting":
            if now - out["observed_since"] >= grace:
                return finish("degraded", "container startup exceeded grace period")
            return finish("starting", "panel reports starting")
        if not spec.get("query_host"):
            self.count(name, spec, before, out)
            return finish("running-unverified", "game query not configured")
        try:
            self.probe(spec["query_host"], spec["query_port"], settings["query_timeout_seconds"])
        except (OSError, ValueError, TimeoutError):
            out["query"] = "failed"
            if not out.get("ever_ready") and now - out["observed_since"] < grace:
                return finish("starting", "game query pending during startup grace")
            return finish("unreachable", "container running, game query failed")
        out["query"] = "responsive"
        out["ever_ready"] = True
        self.count(name, spec, before, out)
        return finish("ready", "game query responded")

    def record(self, name, spec, settings, before, intent, sample):
        status, old = sample["status"], before.get("status")
        bad = before.get("bad", 0) + 1 if status in self.BAD else 0
        good = before.get("good", 0) + 1 if status in self.GOOD else 0
        alarm = before.get("alarm", False)
        events = []
        def emit(kind):
            events.append({"kind": kind, "map": name, "status": status, "previous": old,
                           "expected": sample["expected"], "reason": sample["reason"], "at": sample["sample_at"]})
        if status != old:
            emit("health_state_changed")
        if bad >= settings["failure_threshold"] and not alarm:
            alarm = True
            emit("health_alert")
        elif alarm and good >= settings["recovery_threshold"]:
            alarm = False
            emit("health_recovered")
        elif alarm and status in ("disabled", "offline"):
            alarm = False
            emit("health_alert_suppressed")
        interval = min(settings["max_backoff_seconds"], settings["poll_interval_seconds"] * (2 ** min(bad, 8))) if bad else settings["poll_interval_seconds"]
        self.records[name] = {**sample, "spec": copy.deepcopy(spec), "settings": copy.deepcopy(settings), "intent": intent,
                              "bad": bad, "good": good, "alarm": alarm,
                              "next_poll": self.clock() + interval}
        return events

    def status(self, target="all"):
        with self.ctl.lock:
            names = self.ctl.selected(target, include_disabled=True)
            settings = health_settings(self.ctl.config)
            specs = copy.deepcopy(self.ctl.servers)
        if not settings["enabled"]:
            self.ctl.say("Health monitoring disabled; set health.enabled=true and config reload.")
            return
        with self.lock:
            rows = {name: copy.deepcopy(self.records.get(name)) for name in names}
        counts = {}
        for name, rec in rows.items():
            if not rec or rec["spec"] != specs[name] or rec["settings"] != settings:
                status, detail = "unknown", "no current sample"
            elif self.clock() - rec["sample_time"] > settings["stale_after_seconds"]:
                status, detail = "stale", f"last sample {rec['sample_at']}; metrics unavailable"
            else:
                status = rec["status"]
                metrics = rec["metrics"]
                def display(key, factor=1, suffix=""):
                    value = metrics.get(key)
                    return "n/a" if value is None else f"{value/factor:.1f}{suffix}"
                observed = ("n/a" if rec.get("observed_since") is None or rec["panel_state"] not in ("running", "starting")
                            else f"{rec['sample_time'] - rec['observed_since']:.0f} s")
                detail = (f"panel={rec['panel_state']} expected={rec['expected']} query={rec['query']} "
                          f"CPU={display('cpu_absolute', suffix='%')} RAM={display('memory_bytes', 1048576, ' MiB')} "
                          f"disk={display('disk_bytes', 1048576, ' MiB')} "
                          f"uptime={display('uptime', 1000, ' s')} observed-active={observed} "
                          f"sample={rec['sample_at']} last_api_success={rec['last_api_success'] or 'n/a'} "
                          f"({rec['reason']})")
            counts[status] = counts.get(status, 0) + 1
            self.ctl.say(f"{name}: {status} | {detail} | {self.ctl.save_verifier.summary(name, specs[name])}")
        self.ctl.say("Health summary: " + (", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "no maps"))


def atomic_write(path, data):
    """Replace one file atomically, retaining the old file on write failure."""
    path = pathlib.Path(path)
    fd, temp = tempfile.mkstemp(prefix=".controller-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        # Directory fsync is useful on Linux but not supported on all platforms.
        if os.name == "posix":
            try:
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                pass
    finally:
        pathlib.Path(temp).unlink(missing_ok=True)


class ConfigStore:
    """Controller-local configuration; no game power or console writes."""
    def __init__(self, path, ctl, raw):
        self.path = pathlib.Path(path)
        self.previous = self.path.with_name(self.path.name + ".previous")
        self.ctl = ctl
        self.raw = raw

    @staticmethod
    def decode(raw):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"controller.json is not valid JSON near line {exc.lineno}, column {exc.colno}: {exc.msg}") from None
        except UnicodeDecodeError:
            raise ValueError("controller.json must be a UTF-8 text file") from None
        return validate_config(data)

    def verify_changes(self, candidate):
        old = self.ctl.config
        # Prevent a live reload from redirecting the existing token elsewhere.
        if candidate["panel_url"] != old["panel_url"]:
            raise ValueError("Changing panel_url requires stopping/reconfiguring the controller")
        for name, spec in candidate["servers"].items():
            previous = old["servers"].get(name)
            if previous == spec:
                continue
            if (previous is not None and previous["id"] == spec["id"]
                    and not spec.get("enabled", True)):
                continue
            try:
                state = self.ctl.api.state(spec["id"])
            except Exception:
                raise RuntimeError(f"{name}: API access check failed; configuration unchanged") from None
            if state not in STATES:
                raise RuntimeError(f"{name}: unexpected API state; configuration unchanged")

    def activate(self, candidate, raw):
        previous = self.ctl.servers
        self.ctl.config = candidate
        self.ctl.servers = candidate["servers"]
        self.ctl.enabled = candidate.get("enabled", False)
        with self.ctl.intent_lock:
            enabled_ids = {spec["id"] for spec in candidate["servers"].values() if spec.get("enabled", True)}
            self.ctl.intents = {sid: value for sid, value in self.ctl.intents.items() if sid in enabled_ids}
            self.ctl.intent_revisions = {sid: value for sid, value in self.ctl.intent_revisions.items() if sid in enabled_ids}
            self.ctl.intent_version += 1
            for name, spec in candidate["servers"].items():
                if spec.get("enabled", True) and previous.get(name) != spec:
                    self.ctl.intent_revisions[spec["id"]] = self.ctl.intent_version
        self.ctl.journal.forget_others(enabled_ids)
        self.ctl.journal.event({"kind": "config_changed"})
        self.raw = raw

    def change(self, edit):
        with self.ctl.lock:
            if self.ctl.manual_maintenance_pending:
                raise RuntimeError("Cancel delayed maintenance before changing configuration")
            if self.path.read_bytes() != self.raw:
                raise RuntimeError("Configuration changed on disk; run config reload first")
            candidate = copy.deepcopy(self.ctl.config)
            edit(candidate)
            validate_config(candidate)
            self.verify_changes(candidate)
            if self.path.read_bytes() != self.raw:
                raise RuntimeError("Configuration changed on disk during validation; reload first")
            raw = (json.dumps(candidate, indent=2) + "\n").encode()
            atomic_write(self.previous, self.raw)
            atomic_write(self.path, raw)
            self.activate(candidate, raw)

    def reload(self):
        with self.ctl.lock:
            if self.ctl.manual_maintenance_pending:
                raise RuntimeError("Cancel delayed maintenance before reloading configuration")
            raw = self.path.read_bytes()
            if raw == self.raw:
                return
            candidate = self.decode(raw)
            self.verify_changes(candidate)
            if self.path.read_bytes() != raw:
                raise RuntimeError("Configuration changed during reload; try again")
            atomic_write(self.previous, self.raw)
            self.activate(candidate, raw)

    def list_maps(self):
        with self.ctl.lock:
            for name, spec in self.ctl.servers.items():
                try:
                    state = self.ctl.state(name)
                    if state not in STATES:
                        state = "unknown"
                except Exception:
                    state = "unknown (API unavailable)"
                self.ctl.say(f"{name}: {spec['id']} | {'enabled' if spec.get('enabled', True) else 'disabled'} | {state}")
            if not self.ctl.servers:
                self.ctl.say("No configured maps.")

    def list_groups(self):
        with self.ctl.lock:
            for group, names in self.ctl.config.get("groups", {}).items():
                self.ctl.say(f"{group}: {', '.join(names)}")
            if not self.ctl.config.get("groups"):
                self.ctl.say("No configured groups.")

    @staticmethod
    def apply_options(spec, options):
        seen = set()
        for option in options:
            key, sep, value = option.partition("=")
            if not sep or key not in ("id", "save_command", "query_host", "query_port", "rcon_host", "rcon_port", "game_settings", "crash_restart", "sleep_after_minutes") or key in seen:
                raise ValueError("Invalid or duplicate map option")
            seen.add(key)
            if value == "-" and key.startswith(("query_", "rcon_", "sleep_")):
                spec.pop(key, None)
            elif key.endswith(("_port", "_minutes")):
                spec[key] = int(value)
            else:
                spec[key] = value

    def command(self, parts):
        """Management commands only; rejected edits never change active state."""
        if parts == ["config", "reload"]:
            self.reload()
            self.ctl.say(f"Configuration reloaded ({'LIVE' if self.ctl.enabled else 'READ-ONLY TEST'}). No game power signals sent.")
            return
        if parts == ["map", "list"]:
            self.list_maps()
            return
        if parts == ["group", "list"]:
            self.list_groups()
            return
        if len(parts) < 3:
            raise ValueError("Invalid management command; use help")
        kind, action, name, *args = parts
        if not valid_name(name):
            raise ValueError("Invalid map or group name")

        def edit(config):
            maps = config["servers"]
            groups = config.setdefault("groups", {})
            if kind == "map":
                if action == "add" and args and name not in maps:
                    if any(option.startswith("id=") for option in args[1:]):
                        raise ValueError("Do not specify id twice")
                    maps[name] = {"id": args[0], "enabled": True}
                    self.apply_options(maps[name], args[1:])
                elif action == "edit" and args and name in maps:
                    self.apply_options(maps[name], args)
                elif name in maps and not args and action in ("enable", "disable"):
                    maps[name]["enabled"] = action == "enable"
                elif action == "remove" and not args and name in maps:
                    if any(name in members for members in groups.values()):
                        raise ValueError("Remove this map from its groups first")
                    del maps[name]
                    for entry in config.get("mod_list") or []:
                        if entry["maps"] != "all" and name in entry["maps"]:
                            entry["maps"].remove(name)
                    if config.get("mod_list"):
                        config["mod_list"] = [entry for entry in config["mod_list"] if entry["maps"]]
                else:
                    raise ValueError("Invalid map operation or alias")
            elif kind == "group":
                if action == "set" and args:
                    groups[name] = args
                elif action == "remove" and not args and name in groups:
                    del groups[name]
                else:
                    raise ValueError("Invalid group operation")
            else:
                raise ValueError("Unknown management command")

        self.change(edit)
        self.ctl.say("Configuration saved. No game power signals sent.")


def shutdown_maps(ctl, guard):
    """Stop eligible maps and report a failed shutdown before notifier drain."""
    with ctl.lock:
        if not ctl.enabled:
            ctl.say("Test mode: no game servers stopped.")
            return
        names = ctl.selected("all")
        if not names:
            ctl.say("No enabled maps; no game servers stopped.")
            return
        guard.touch()
        try:
            ok = ctl.run_target("stop", "all", source="shutdown")
        except Exception:
            ok = False
        if ok:
            guard.unlink(missing_ok=True)
        else:
            ctl.say("WARNING: shutdown incomplete; autostart will be blocked until explicit start all.")
            ctl.emit("shutdown_failed", maps=names, reason="shutdown incomplete; autostart blocked")


def leave_maps_running(ctl, marker):
    """Controller-only shutdown for a prepared update."""
    with ctl.lock:
        ctl.say("Update prepared: maps left in their current state. No game servers stopped.")
        try:
            marker.touch()
        except OSError:
            ctl.say("WARNING: could not record the update; autostart may start offline maps at the next start.")


def update_marker_valid(marker, *, wall=time.time):
    """True once after a prepared update; a stale marker means normal autostart."""
    try:
        age = wall() - marker.stat().st_mtime
        marker.unlink()
    except OSError:
        return False
    return -60 <= age <= UPDATE_MARKER_SECONDS  # stale, for example after a host outage


def report_interrupted(ctl, operations, states):
    """Explain what a killed controller was doing. Nothing is ever repeated."""
    for item in operations:
        when = datetime.datetime.fromtimestamp(item["started"], datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        ctl.say(f"INTERRUPTED: {item['action']} of {', '.join(item['maps'])} ({item['source']}, {when}) was cut off. It is not repeated.")
        for name in item["maps"]:
            sent = item["signals"].get(name, [])
            ctl.say(f"  {name}: {' and '.join(sent) + ' signal sent' if sent else 'no power signal sent'}; now {states.get(name, 'unknown')}")
            if name not in ctl.servers or not sent:
                continue
            if item["action"] == "restart":
                ctl.journal.remember(ctl.sid(name), "online")
            elif item["action"] == "stop" and states.get(name) in ("offline", "stopping"):
                ctl.remember_stop(ctl.sid(name), item["source"])
        ctl.emit("operation_interrupted", action=item["action"], maps=item["maps"], source=item["source"],
                 reason="controller stopped during the operation; not repeated")


def restore_maps(ctl, *, resumed, autostart, blocked):
    """Compare remembered wishes with the panel, then start only maps that should be online."""
    names = ctl.selected("all")
    for name in ctl.servers:
        if ctl.sid(name) in ctl.journal.unfinished:
            ctl.say(f"{name}: THE LAST RESTORE DID NOT FINISH. The world can be incomplete, so this map does not start. Restore a backup, or check the world and type backup accept {name}.")
    interrupted = ctl.journal.interrupted()
    _, states = ctl.parallel(ctl.state, names if ctl.enabled or interrupted else [])
    report_interrupted(ctl, interrupted, states)
    if not ctl.enabled or not names:
        return
    wanted = ctl.journal.desired()
    start, kept = [], []
    starting = autostart and not resumed and not blocked and not ctl.journal.failed
    for name in names:
        state, wish = states.get(name), wanted.get(ctl.sid(name))
        active = state in ("running", "starting")
        if starting:
            # A map that someone started in the panel meanwhile is adopted as online.
            (kept if wish == "offline" and not active else start).append(name)
        elif active and (resumed or wish):
            ctl.record_intent(name, "online")  # health must still notice a later outage
        elif state == "offline" and wish == "online":
            ctl.record_intent(name, "online")  # health reports the outage; nothing is started
    for name in names:
        if states.get(name) == "offline" and wanted.get(ctl.sid(name)) == "offline":
            ctl.record_intent(name, "offline")
    if resumed:
        running = [name for name in names if states.get(name) in ("running", "starting")]
        ctl.say(f"Resumed after controller update; no maps started. Running maps: {', '.join(running) or 'none'}.")
    elif autostart and blocked:
        ctl.say("AUTOSTART BLOCKED: previous shutdown was incomplete. Review status and explicitly run start all.")
    elif autostart and ctl.journal.failed:
        ctl.say("AUTOSTART BLOCKED: the operation journal is unavailable, so it is unknown which maps should stay offline. Use start TARGET.")
    if kept:
        ctl.say(f"Not started: {', '.join(kept)}. An operator or schedule stopped this earlier; use start to bring a map online.")
    if start:
        ctl.run("start", start, source="autostart")


def show_history(ctl, options):
    def when(value):
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    if not options:
        lines = [f"{when(x['started'])} | {x['action']} {', '.join(x['maps'])} | {x['source']} | {x['status']}" for x in reversed(ctl.journal.recent())]
    elif options[0] in ("events", "problems") and len(options) <= 2 and all(valid_name(x) for x in options[1:]):
        lines = []
        for item in reversed(ctl.journal.events(20, name=options[1] if len(options) == 2 else None, problems=options[0] == "problems")):
            extra = [item[key] for key in ("action", "schedule", "source", "status", "reason", "version") if item.get(key)]
            lines.append(" | ".join([when(item["at"]), item["level"].upper(), item["kind"].replace("_", " "), ", ".join(item["maps"]) or "-", *extra]))
    else:
        raise ValueError("Use history, history events [MAP] or history problems [MAP]")
    for line in lines:
        ctl.say(line)
    if not lines:
        ctl.say("Nothing recorded yet.")


def import_map(ctl, store, inventory, sid, name):
    """Add a discovered server on explicit request; it stays disabled until the operator enables it."""
    spec = inventory.proposal(sid, RconClient.private_address)

    def edit(config):
        if not valid_name(name) or name in config["servers"] or name in config.get("groups", {}):
            raise ValueError("Use a free name with lowercase letters, digits, - or _")
        config["servers"][name] = spec
    store.change(edit)
    ctl.say(f"Added {name}, disabled. No map was started.")
    missing = [prefix for prefix in ("rcon", "query") if f"{prefix}_host" not in spec]
    if missing:
        ctl.say(f"Not visible in the panel: {' and '.join(missing)} address. Add it with map edit {name} "
                + " ".join(f"{prefix}_host=ADDRESS {prefix}_port=PORT" for prefix in missing))
    ctl.say(f"Next: map enable {name}, then setup to create its key file, fill in the RCON password under Files, and run check.")


def optional_web(ctl, monitor, guard, scheduler=None, inventory=None, settings=None, editor=None, recovery=None, profiles=None, whitelist=None):
    """A missing or damaged optional interface must never take the controller down."""
    try:
        from ark_web import start_web
    except (ImportError, SyntaxError, OSError, ValueError):
        ctl.say("Web interface unavailable: app/ark_web.py or a file in app/web is missing or damaged. Controller continues.")
        return None
    try:
        if ensure_web_key(ROOT):
            ctl.say("Created secrets/webui.key with a random dashboard password. Read it under Files; the username is admin.")
    except OSError:
        pass  # start_web reports the unusable key
    return start_web(ctl, monitor, guard, ROOT, scheduler, inventory, settings, editor, recovery, profiles, whitelist)


def optional_join(ctl, monitor):
    try:
        from ark_join import start_join
    except (ImportError, SyntaxError, OSError, ValueError):
        ctl.say("Join page unavailable: app/ark_join.py is missing or damaged. Controller continues.")
        return None
    return start_join(ctl, monitor, ROOT)


def public_addresses():
    """Like the join page, this is optional and must not stop the controller when its file is missing."""
    try:
        from ark_join import join_addresses
    except (ImportError, SyntaxError):
        return {}, None
    return join_addresses(ROOT)


def check_setup(ctl):
    try:
        from ark_web import load_settings
    except (ImportError, SyntaxError, OSError, ValueError):
        load_settings = None
    protect_keys(ROOT)  # files just made in the panel are world-readable
    return run_check(ctl, ROOT, ctl.say, probe=a2s_probe, load_web=load_settings)


def console_line(message):
    """Write the text and its line end together, so parallel messages do not share a line."""
    sys.stdout.write(f"{message}\n")
    sys.stdout.flush()


def main():
    try:
        make_folders(ROOT)
    except (LayoutError, OSError) as exc:
        detail = f"{type(exc).__name__}: could not make the folders config, secrets and data" if isinstance(exc, OSError) else exc
        raise SystemExit(f"FILE LOCATION ERROR: {detail}. No map was touched. Correct this under Files and start the controller again.") from None
    try:
        lock = InstanceLock(locate(ROOT, ".instance-lock"))
    except AlreadyRunning as exc:
        raise SystemExit(f"NOT STARTED: {exc}. No map was touched.") from None
    except OSError as exc:
        raise SystemExit(f"NOT STARTED: the data folder is not writable ({type(exc).__name__}). No map was touched.") from None
    journal = None
    try:
        journal = Journal(locate(ROOT, "controller.sqlite3"), say=console_line)
        serve(journal)
    finally:
        if journal:
            journal.close()
        lock.close()


def serve(journal):
    path = locate(ROOT, "controller.json")
    try:
        raw = path.read_bytes()
        config = ConfigStore.decode(raw)
        api = ApiClient(config["panel_url"], locate(ROOT, "api.key"))
    except (OSError, ValueError) as exc:
        detail = "config/controller.json is missing or unreadable" if isinstance(exc, OSError) else exc
        # A readable reason instead of a traceback; no map has been touched.
        raise SystemExit(f"CONFIGURATION ERROR: {detail}. Correct the file under Files and start the controller again.") from None
    protect_keys(ROOT)
    ctl = Controller(config, api, log=console_line, journal=journal)
    store = ConfigStore(path, ctl, raw)
    notifier = DiscordNotifier(ctl, ROOT / "secrets")
    ctl.event_sink = notifier.publish
    monitor = HealthMonitor(ctl, event=lambda payload: ctl.emit(**payload))
    scheduler = Scheduler(ctl, locate(ROOT, "scheduler-state.json"), atomic_write)
    guard = locate(ROOT, ".shutdown-incomplete")
    update_marker = locate(ROOT, ".update-prepared")

    def help_text():
        ctl.say("Commands: status [all|alias|group], start/stop/restart/save all|alias|group, help")
        ctl.say("Setup: setup (create key files) | check (test the configuration; changes nothing)")
        ctl.say("Maps: discover (compare with the panel) | discover import ID NAME")
        ctl.say("      map list | map add ALIAS ID [key=value ...] | map edit ALIAS key=value ...")
        ctl.say("      map enable/disable/remove ALIAS | group list | group set GROUP ALIAS ... | group remove GROUP")
        ctl.say("      config reload | health [all|alias|group] | players [all|alias|group] | save-status [all|alias|group]")
        ctl.say("      schedule list/history/enable/disable NAME | backup status|verify | backup all|alias|group | discord test | discord bot")
        ctl.say("      schedule mode [normal|keep-on|away|paused [DAYSd]] (hold back scheduled actions)")
        ctl.say("      stop/restart TARGET force (overrides player presence only)")
        ctl.say("      stop/restart TARGET force in DURATION (e.g. 5m, 60s) or force countdown (configured delay)")
        ctl.say("      maintenance status | maintenance cancel")
        ctl.say("      broadcast all|alias|group MESSAGE | day all|alias|group (morning, without rain and fog) | version")
        ctl.say("      settings (differences in game settings) | settings MAP (changes from the defaults)")
        ctl.say("      settings set MAP|all NAME VALUE|default | settings changes | settings cancel ID | settings accept MAP")
        ctl.say("      backup enable|disable | backup retain LAST DAILY WEEKLY|off | backup restore MAP ID | backup accept MAP | backup offsite")
        ctl.say("      mods (mods per map and updates on Steam) | game (version of the ARK server per map)")
        ctl.say("      whitelist | whitelist add ID NAME | whitelist remove ID | whitelist sync MAP on|off | whitelist resolve MAP add|overwrite")
        ctl.say("      profiles | profiles show NAME | profiles save MAP NAME | profiles apply MAP|all NAME | profiles delete NAME")
        ctl.say("      recovery (maps that crashed and their automatic start) | sleep (maps that stop when nobody plays)")
        ctl.say("      history (operations) | history events|problems [MAP]")
        ctl.say("      update check | update prepare | update cancel (stop or reinstall the controller without stopping maps)")
        ctl.say("Stop and Restart require a World Saved reply over fresh private RCON; file verification is mandatory where enabled.")

    def show_version():
        ctl.say(f"Controller version {VERSION}; mode: {'LIVE' if ctl.enabled else 'READ-ONLY TEST'}")

    show_version()
    journal.event({"kind": "controller_started", "version": VERSION, "mode": "live" if ctl.enabled else "read-only"})
    ctl.say("ARK Cluster Controller ready")
    help_text()
    if is_example(config):
        ctl.say(f"SETUP NEEDED: this is the example configuration. Follow {QUICKSTART} or run setup for the next step.")
    else:
        ctl.run_target("status", "all")
    updates = UpdateChecker(ctl)
    inventory, settings = Inventory(ctl), SettingsReader(ctl)
    # These two guard every start, so they must exist before the first map can start.
    editor = SettingsEditor(ctl, settings)
    whitelist = PlayerList(ctl, editor, locate(ROOT, "player-list.json"), atomic_write)
    restore_maps(ctl, resumed=ctl.enabled and update_marker_valid(update_marker),
                 autostart=config.get("autostart", True), blocked=guard.exists())

    recovery = CrashRecovery(ctl, monitor)
    notifier.start()
    monitor.start()
    scheduler.start()
    updates.start()
    if not is_example(config):
        inventory.start()
    profiles = Profiles(ctl, settings, editor, locate(ROOT, "settings-profiles.json"), atomic_write)
    web = optional_web(ctl, monitor, guard, scheduler, inventory, settings, editor, recovery, profiles, whitelist)
    activity, mods, schedules = Activity(ctl, monitor), Mods(ctl, settings, monitor), Schedules(ctl, store, scheduler)
    game = GameUpdates(ctl, monitor, mods)
    scheduler.outdated = game.due
    game.start()
    sleep = Sleep(ctl, monitor, scheduler, store)
    sleep.start()
    offsite = Offsite(ctl, locate(ROOT, "offsite.key"))
    offsite.start()
    bot = Bot(ctl, monitor, locate(ROOT, "discord-bot.key"), store, mods=mods, addresses=public_addresses)
    sink = ctl.event_sink

    def heard(event):
        bot.hear(event)
        sink(event)
    ctl.event_sink, ctl.bot = heard, bot
    bot.start()
    if web:
        web.access.write = atomic_write
        web.store, web.activity, web.mods, web.schedules, web.game, web.mod_list, web.sleep, web.bot = store, activity, mods, schedules, game, ModList(ctl, store, mods), sleep, bot
    join = optional_join(ctl, monitor)
    for line in sys.stdin:
        try:
            # Free text: parse before shell-style quoting, so apostrophes work.
            words = line.split(None, 2)
            if words and words[0].lower() == "broadcast":
                if len(words) != 3:
                    raise ValueError("Use broadcast all|alias|group MESSAGE")
                ctl.announce(ctl.selected(words[1]), words[2])
                continue
            parts = shlex.split(line)
            if not parts:
                continue
            parts[0] = parts[0].lower()
            if parts[0] == "day":
                if len(parts) != 2:
                    raise ValueError("Use day all|alias|group")
                ctl.make_day(ctl.selected(parts[1]))
                continue
            if parts == ["version"]:
                show_version()
                continue
            if parts == ["setup"]:
                prepare_files(ctl.config, ROOT, ctl.say)
                continue
            if parts[0] == "discover":
                if parts == ["discover"]:
                    inventory.show()
                elif len(parts) == 4 and parts[1] == "import":
                    import_map(ctl, store, inventory, parts[2], parts[3])
                else:
                    raise ValueError("Use discover or discover import ID NAME")
                continue
            if parts == ["check"]:
                check_setup(ctl)
                continue
            if parts == ["mods"]:
                mods.show()
                continue
            if parts == ["sleep"]:
                sleep.show()
                continue
            if parts == ["discord", "bot"]:
                bot.show()
                continue
            if parts == ["game"]:
                game.show()
                continue
            if parts[0] == "whitelist":
                whitelist.command(parts[1:])
                continue
            if parts[0] == "profiles":
                profiles.command(parts[1:])
                continue
            if parts[0] == "settings":
                if not editor.command(parts[1:]):
                    settings.show(parts[1:])
                continue
            if parts == ["recovery"]:
                recovery.show()
                continue
            if parts[0] == "history":
                show_history(ctl, parts[1:])
                continue
            if parts == ["help"]:
                help_text()
                continue
            if parts == ["shutdown"]:
                updates.close()
                game.close()
                sleep.close()
                offsite.close()
                bot.close()
                inventory.close()
                updating = ctl.enabled and ctl.update_pending()
                if web:
                    web.close()
                if join:
                    join.close()
                scheduler.close()
                monitor.close()
                if updating:
                    leave_maps_running(ctl, update_marker)
                else:
                    shutdown_maps(ctl, guard)
                notifier.close()
                journal.event({"kind": "controller_stopped", "reason": "update prepared; maps left running" if updating else "normal stop"})
                ctl.say("Controller shutting down.")
                return
            if parts[0] == "save-status":
                if len(parts) > 2:
                    raise ValueError("Use save-status [all|alias|group]")
                ctl.save_verifier.show(parts[1] if len(parts) == 2 else "all")
                continue
            if parts[0] == "players":
                if len(parts) > 2:
                    raise ValueError("Use players [all|alias|group]")
                ctl.players.show(parts[1] if len(parts) == 2 else "all")
                continue
            if parts[0] == "schedule" and schedules.command(parts[1:]):
                continue
            if parts[0] == "schedule":
                if parts == ["schedule", "list"] or parts == ["schedule", "preview"]:
                    scheduler.show()
                elif parts == ["schedule", "history"]:
                    scheduler.show(history=True)
                elif len(parts) == 3 and parts[1] in ("enable", "disable"):
                    def edit(candidate):
                        for item in candidate.get("scheduler", {}).get("schedules", []):
                            if item.get("name") == parts[2]:
                                item["enabled"] = parts[1] == "enable"
                                return
                        raise ValueError("Unknown schedule")
                    store.change(edit)
                else:
                    raise ValueError("Use schedule list/history/preview, schedule enable/disable NAME or schedule mode")
                continue
            if parts[0] == "update":
                if parts == ["update", "prepare"]:
                    ctl.prepare_update(scheduled=lambda: bool(scheduler.pending))
                elif parts == ["update", "cancel"]:
                    ctl.cancel_update()
                elif parts == ["update", "check"]:
                    updates.check(manual=True)
                else:
                    raise ValueError("Use update check, update prepare or update cancel")
                continue
            if parts[0] == "maintenance":
                if parts == ["maintenance", "status"]:
                    scheduler.manual.show()
                elif parts == ["maintenance", "cancel"]:
                    scheduler.cancel_manual()
                else:
                    raise ValueError("Use maintenance status or maintenance cancel")
                continue
            if parts[0] == "backup" and ctl.backup.panel.command(parts[1:], lambda **wanted: switch(store, **wanted)):
                continue
            if parts in (["backup", "status"], ["backup", "verify"]):
                ctl.backup.status(force=parts[1] == "verify")
                continue
            if parts == ["discord", "test"]:
                ctl.say(f"Discord test queued for {notifier.publish({'kind': 'test', 'reason': 'manual test'}, test=True)} destination(s).")
                continue
            if parts[0] == "health":
                if len(parts) > 2:
                    raise ValueError("Use health [all|alias|group]")
                monitor.status(parts[1] if len(parts) == 2 else "all")
                continue
            if parts[0] in ("map", "group", "config"):
                store.command(parts)
                continue
            if parts == ["status"]:
                parts.append("all")
            if (parts[0] in ("stop", "restart") and len(parts) >= 3 and parts[2] == "force"
                    and len(parts) != 3):
                if len(parts) == 5 and parts[3] == "in":
                    seconds = parse_delay(parts[4])
                elif len(parts) == 4 and parts[3] == "countdown":
                    seconds = None
                else:
                    raise ValueError("Use stop/restart TARGET force in DURATION or force countdown")
                scheduler.queue_manual(parts[0], parts[1], seconds)
                continue
            forced = len(parts) == 3 and parts[0] in ("stop", "restart") and parts[2] == "force"
            if (not forced and len(parts) != 2) or parts[0] not in ("status", "start", "stop", "restart", "save", "backup"):
                help_text()
                continue
            ok = ctl.run_target(parts[0], parts[1], force_players=forced)
            if ok and parts == ["start", "all"]:
                guard.unlink(missing_ok=True)
        except (ValueError, RuntimeError, OSError) as exc:
            ctl.say(f"ERROR: {exc}")
    updates.close()
    game.close()
    sleep.close()
    offsite.close()
    bot.close()
    inventory.close()
    if web:
        web.close()
    if join:
        join.close()
    scheduler.close()
    monitor.close()
    notifier.close()

