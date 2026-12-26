#!/usr/bin/env python3
"""Pterodactyl cluster controller. Python 3.12+, standard library only."""
import concurrent.futures
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
VERSION = "0.1.0"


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


def validate_config(data):
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a JSON object")
    if type(data.get("enabled", False)) is not bool:
        raise ValueError("enabled must be a boolean")
    if type(data.get("autostart", True)) is not bool:
        raise ValueError("autostart must be a boolean")
    for key, default, low, high in (
        ("save_wait_seconds", 15, 1, 120),
        ("stop_timeout_seconds", 180, 15, 900),
        ("max_parallel", 4, 1, 20),
    ):
        value = data.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} must be an integer from {low} to {high}")
    if not isinstance(data.get("panel_url"), str):
        raise ValueError("panel_url is required")
    maps = data.get("servers")
    if not isinstance(maps, dict) or not maps:
        raise ValueError("servers must be a non-empty object")
    ids = set()
    for name, spec in maps.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9_-]+", name) or name == "all":
            raise ValueError(f"Invalid server alias: {name}")
        if not isinstance(spec, dict):
            raise ValueError(f"{name}: expected an object")
        sid = spec.get("id")
        if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{8}", sid) or sid in ids:
            raise ValueError(f"{name}: invalid or duplicate short server ID")
        ids.add(sid)
        command = spec.get("save_command", "saveworld")
        if not isinstance(command, str) or not command.strip() or "\n" in command or "\r" in command:
            raise ValueError(f"{name}: save_command must be a non-empty single-line game command")
    return data


class Controller:
    def __init__(self, config, api, *, sleep=time.sleep, clock=time.monotonic, log=print):
        self.config = validate_config(config)
        self.servers = config["servers"]
        self.enabled = config.get("enabled", False)
        self.api = api
        self.sleep = sleep
        self.clock = clock
        self.log = log

    def say(self, message):
        self.log(message)

    def sid(self, name):
        return self.servers[name]["id"]

    def state(self, name):
        return self.api.state(self.sid(name))

    def parallel(self, fn, names):
        names = list(names)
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
        self.api.command(self.sid(name), self.servers[name].get("save_command", "saveworld"))
        self.say(f"{name}: save command accepted by API (not a confirmed disk write)")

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
            self.say(f"Waiting {delay}s before sending stop signals.")
            self.sleep(delay)
        ok, _ = self.parallel(lambda name: self.stop_after_save(name, states[name]), names)
        return ok

    def run(self, cmd, names):
        names = list(names)
        if not names or any(name not in self.servers for name in names):
            raise ValueError("Unknown or empty server selection")
        if cmd == "status":
            return self.parallel(lambda name: self.say(f"{name}: {self.state(name)}"), names)[0]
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


def main():
    config = validate_config(json.loads((ROOT / "controller.json").read_text(encoding="utf-8")))
    api = ApiClient(config["panel_url"], ROOT / "api.key")
    ctl = Controller(config, api, log=lambda message: print(message, flush=True))
    names = list(ctl.servers)
    guard = ROOT / ".shutdown-incomplete"

    def help_text():
        ctl.say("Commands: status [all|alias], start/stop/restart/save all|alias, help")
        ctl.say("Servers: " + ", ".join(names))
        ctl.say("Stop and Restart first send save commands and wait before graceful stop.")

    ctl.say(f"Controller version {VERSION}; mode: {'LIVE' if ctl.enabled else 'READ-ONLY TEST'}")
    ctl.say("ARK Cluster Controller ready")
    help_text()
    ctl.run("status", names)
    if ctl.enabled and config.get("autostart", True):
        if guard.exists():
            ctl.say("AUTOSTART BLOCKED: previous shutdown was incomplete. Review status and explicitly run start all.")
        else:
            ctl.run("start", names)

    for line in sys.stdin:
        parts = line.strip().lower().split()
        if not parts:
            continue
        if parts == ["help"]:
            help_text()
            continue
        if parts == ["shutdown"]:
            if not ctl.enabled:
                ctl.say("Test mode: no game servers stopped.")
            else:
                guard.touch()
                if ctl.run("stop", names):
                    guard.unlink(missing_ok=True)
                else:
                    ctl.say("WARNING: shutdown incomplete; autostart will be blocked until explicit start all.")
            ctl.say("Controller shutting down.")
            return
        if parts == ["status"]:
            parts.append("all")
        if len(parts) != 2 or parts[0] not in ("status", "start", "stop", "restart", "save") or parts[1] not in ("all", *names):
            help_text()
            continue
        selected = names if parts[1] == "all" else [parts[1]]
        ok = ctl.run(parts[0], selected)
        if ok and parts == ["start", "all"]:
            guard.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
