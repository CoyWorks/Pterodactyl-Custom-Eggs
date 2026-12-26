#!/usr/bin/env python3
"""Pterodactyl cluster controller. Python 3.12+, standard library only."""
import concurrent.futures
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

ROOT = pathlib.Path(__file__).resolve().parent
VERSION = "0.2.0-dev"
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

    def request(self, server_id, endpoint, payload=None):
        token = self.key_path.read_text(encoding="utf-8").strip()
        if not token:
            raise RuntimeError("api.key is empty")
        req = urllib.request.Request(
            f"{self.base}/api/client/servers/{server_id}/{endpoint}",
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                     "Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        try:
            with self.opener.open(req, timeout=15) as result:
                raw = result.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"API HTTP {exc.code}: {endpoint}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f"API connection failed: {type(exc).__name__}") from None

    def state(self, server_id):
        return self.request(server_id, "resources")["attributes"]["current_state"]

    def power(self, server_id, signal):
        self.request(server_id, "power", {"signal": signal})

    def command(self, server_id, command):
        self.request(server_id, "command", {"command": command})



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
        # Only the known ASE positive response counts as an accepted save.
        # No console fallback, automatic retry, or arbitrary RCON command.
        if spec.get("save_command", "saveworld").strip().casefold() != "saveworld":
            raise ValueError("ARK SE direct saves require the SaveWorld command")
        if not valid_name(name) or not spec.get("rcon_host") or not spec.get("rcon_port"):
            raise ValueError("RCON endpoint missing; configure rcon_host and rcon_port")
        try:
            password = (self.root / f"rcon.{name}.key").read_bytes().rstrip(b"\r\n")
        except OSError:
            raise RuntimeError("RCON key file missing or unreadable") from None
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
                self.send(sock, 2, 2, b"SaveWorld", deadline)
                for _ in range(4):
                    rid, response_type, response = self.read_packet(sock, deadline)
                    if rid != 2 or response_type != 0:
                        raise ValueError("Unexpected RCON command response")
                    if response.strip():
                        if response.strip().lower() == b"world saved":
                            return
                        raise RuntimeError("ARK did not return the expected World Saved confirmation")
                raise RuntimeError("Empty RCON command response; save unconfirmed")
        except OSError:
            raise RuntimeError("RCON connection failed, timed out or closed; save unconfirmed") from None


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
    return data


class Controller:
    def __init__(self, config, api, *, rcon=None, sleep=time.sleep, clock=time.monotonic, log=print):
        self.config = validate_config(config)
        self.servers = config["servers"]
        self.enabled = config.get("enabled", False)
        self.api = api
        self.rcon = rcon if rcon is not None else RconClient(ROOT)
        self.sleep = sleep
        self.clock = clock
        self.log = log
        self.lock = threading.RLock()

    def say(self, message):
        self.log(message)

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
            if self.state(name) == "offline":
                self.say(f"{name}: offline")
                return
            self.sleep(3)
        raise RuntimeError("Timed out waiting for offline state")

    def start_one(self, name):
        current = self.state(name)
        if current == "stopping":
            self.wait_offline(name)
            current = self.state(name)
        if current in ("running", "starting"):
            self.say(f"{name}: already {current}")
        elif current == "offline":
            self.api.power(self.sid(name), "start")
            self.say(f"{name}: start accepted (use status to check readiness)")
        else:
            raise RuntimeError(f"Unexpected state: {current}")

    def save_one(self, name):
        if self.state(name) != "running":
            raise RuntimeError("Not running; cannot save")
        self.rcon.save_world(name, self.servers[name], timeout=self.config.get("rcon_timeout_seconds", 60))
        self.say(f"{name}: World Saved (ARK RCON confirmation; disk durability not independently verified)")

    def prepare_stop(self, name):
        current = self.state(name)
        if current not in ("running", "offline", "stopping"):
            raise RuntimeError(f"Cannot safely save while state is {current}")
        return current

    def stop_after_save(self, name, previous):
        current = self.state(name)
        if current == "offline":
            self.say(f"{name}: already offline")
            return
        if current == "stopping":
            self.wait_offline(name)
            return
        if previous != "running" or current != "running":
            raise RuntimeError(f"State changed from {previous} to {current}; refusing unsafe stop")
        self.api.power(self.sid(name), "stop")
        self.say(f"{name}: graceful stop accepted")
        self.wait_offline(name)

    def stop_group(self, names):
        self.say("Pre-stop save phase: checking all selected servers.")
        ok, states = self.parallel(self.prepare_stop, names)
        if not ok:
            self.say("STOP ABORTED: preflight failed. No new stop signals sent.")
            return False
        running = [name for name in names if states[name] == "running"]
        if running:
            ok, _ = self.parallel(self.save_one, running)
            if not ok:
                self.say("STOP ABORTED: a save command failed. No new stop signals sent.")
                return False
            delay = self.config.get("save_wait_seconds", 15)
            self.say(f"Waiting {delay}s after confirmed SaveWorld before sending stop signals.")
            self.sleep(delay)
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

    def run_target(self, cmd, target):
        # Resolve the roster and execute under the same lock. No config edits
        # can race the operation, including future scheduler invocations.
        with self.lock:
            names = self.selected(target, include_disabled=(cmd == "status"))
            if not names:
                self.say("No eligible maps selected.")
                return False
            return self.run(cmd, names)

    def run(self, cmd, names):
        with self.lock:
            return self._run(cmd, list(names))

    def _run(self, cmd, names):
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
            return self.stop_group(names)
        if cmd == "restart":
            if not self.stop_group(names):
                self.say("RESTART ABORTED: pre-save or shutdown failed.")
                return False
            return self.parallel(self.start_one, names)[0]
        if cmd in ("start", "save"):
            return self.parallel(self.start_one if cmd == "start" else self.save_one, names)[0]
        raise ValueError("Unknown command")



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
        return validate_config(json.loads(raw))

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
        self.ctl.config = candidate
        self.ctl.servers = candidate["servers"]
        self.ctl.enabled = candidate.get("enabled", False)
        self.raw = raw

    def change(self, edit):
        with self.ctl.lock:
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
            if not sep or key not in ("id", "save_command", "query_host", "query_port", "rcon_host", "rcon_port") or key in seen:
                raise ValueError("Invalid or duplicate map option")
            seen.add(key)
            if value == "-" and key.startswith(("query_", "rcon_")):
                spec.pop(key, None)
            elif key.endswith("_port"):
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


def main():
    path = ROOT / "controller.json"
    raw = path.read_bytes()
    config = ConfigStore.decode(raw)
    api = ApiClient(config["panel_url"], ROOT / "api.key")
    ctl = Controller(config, api, log=lambda message: print(message, flush=True))
    store = ConfigStore(path, ctl, raw)
    guard = ROOT / ".shutdown-incomplete"

    def help_text():
        ctl.say("Commands: status [all|alias|group], start/stop/restart/save all|alias|group, help")
        ctl.say("Maps: map list | map add ALIAS ID [key=value ...] | map edit ALIAS key=value ...")
        ctl.say("      map enable/disable/remove ALIAS | group list | group set GROUP ALIAS ... | group remove GROUP")
        ctl.say("      config reload")
        ctl.say("Stop and Restart require a World Saved reply over fresh private RCON before graceful stop.")

    ctl.say(f"Controller version {VERSION}; mode: {'LIVE' if ctl.enabled else 'READ-ONLY TEST'}")
    ctl.say("ARK Cluster Controller ready")
    help_text()
    ctl.run_target("status", "all")
    if ctl.enabled and config.get("autostart", True):
        if guard.exists():
            ctl.say("AUTOSTART BLOCKED: previous shutdown was incomplete. Review status and explicitly run start all.")
        elif ctl.selected("all"):
            ctl.run_target("start", "all")

    for line in sys.stdin:
        try:
            parts = shlex.split(line)
            if not parts:
                continue
            parts[0] = parts[0].lower()
            if parts == ["help"]:
                help_text()
                continue
            if parts == ["shutdown"]:
                with ctl.lock:
                    if not ctl.enabled:
                        ctl.say("Test mode: no game servers stopped.")
                    elif not ctl.selected("all"):
                        ctl.say("No enabled maps; no game servers stopped.")
                    else:
                        guard.touch()
                        if ctl.run_target("stop", "all"):
                            guard.unlink(missing_ok=True)
                        else:
                            ctl.say("WARNING: shutdown incomplete; autostart will be blocked until explicit start all.")
                ctl.say("Controller shutting down.")
                return
            if parts[0] in ("map", "group", "config"):
                store.command(parts)
                continue
            if parts == ["status"]:
                parts.append("all")
            if len(parts) != 2 or parts[0] not in ("status", "start", "stop", "restart", "save"):
                help_text()
                continue
            ok = ctl.run_target(parts[0], parts[1])
            if ok and parts == ["start", "all"]:
                guard.unlink(missing_ok=True)
        except (ValueError, RuntimeError, OSError) as exc:
            ctl.say(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
