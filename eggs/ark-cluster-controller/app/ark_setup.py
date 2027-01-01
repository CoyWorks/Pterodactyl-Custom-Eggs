# SPDX-License-Identifier: GPL-3.0-only
"""First-time setup: guided questions, protected key files and a read-only check.

Run "python3 ark_setup.py" in the controller container for the guided setup.
Nothing here starts, stops or saves a map, and secrets are never displayed.
"""
import concurrent.futures
import copy
import getpass
import ipaddress
import json
import os
import pathlib
import re
import secrets
import stat
import sys
import tempfile
import urllib.parse

from ark_backups import check_rows
from ark_integrations import backup_settings, webhook_url
from ark_maintenance import count_players, player_settings
from ark_inventory import cluster_findings, describe
from ark_paths import KEY_GLOBS, LayoutError, adopt, is_example, locate, make_folders
from ark_save_verification import timestamp_ns, verification_settings
from ark_recovery import restart_mode
from ark_settings import read_mode

ROOT = pathlib.Path(__file__).resolve().parent.parent  # the server root, above app/
QUICKSTART = "https://github.com/CoyWorks/Pterodactyl-Custom-Eggs/blob/main/eggs/ark-cluster-controller/docs/QUICKSTART.md"
STALE_WORLD_SECONDS = 2 * 3600
DISCORD_EVENTS = ["health_alert", "health_recovered", "schedule_*", "backup_*", "restore_*", "operation_*", "maintenance_*",
                  "restart_failed", "shutdown_failed", "save_verification_*", "update_available", "web_denied", "map_*", "cluster_*", "setting_*", "player_list_*", "mod_updated"]


def web_enabled(root):
    try:
        data = json.loads(locate(root, "webui.json").read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("enabled") is True
    except (OSError, ValueError):
        return False


def protect_keys(root):
    """Files made in the panel are world-readable. Make every key file private."""
    for path in (path for pattern in KEY_GLOBS for path in (pathlib.Path(root) / "secrets").glob(pattern)):
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_mode & 0o077:
                path.chmod(0o600)
        except OSError:
            pass  # check reports unreadable files


def expected_keys(config, root):
    """Key files this configuration needs, with a hint about their contents."""
    keys = [] if is_example(config) else [("api.key", "Client API key of the dedicated panel account")]
    if not is_example(config):
        keys += [(f"rcon.{name}.key", f"RCON (server admin) password of {name}")
                 for name, spec in config["servers"].items() if spec.get("enabled", True)]
    if config.get("discord", {}).get("enabled"):
        keys += [(f"discord.{name}.key", f"Discord webhook URL for {name}")
                 for name in config["discord"].get("destinations", {})]
    if config.get("backup", {}).get("enabled") and config["backup"].get("method", "bridge") == "bridge":
        keys.append(("backup.key", "the secret shared with the backup bridge"))
    return keys


def empty(path):
    return not path.exists() or (path.is_file() and not path.read_bytes().strip())


def ensure_web_key(root):
    """Create the dashboard password if the dashboard is enabled without one."""
    path = locate(root, "webui.key")
    if path.is_symlink() or not web_enabled(root) or not empty(path):
        return False
    write_secret(path, secrets.token_hex(32))
    return True


def write_secret(path, text):
    replace(path, (text + "\n").encode("utf-8"), 0o600)


def replace(path, data, mode):
    """Atomic write that keeps the controller account as owner, also when run as root."""
    path = pathlib.Path(path)
    fd, name = tempfile.mkstemp(prefix=".setup-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if os.name == "posix":
                os.fchmod(stream.fileno(), mode)
                if os.geteuid() == 0:
                    owner = path.parent.stat()
                    os.fchown(stream.fileno(), owner.st_uid, owner.st_gid)
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        pathlib.Path(name).unlink(missing_ok=True)


def prepare_files(config, root, say):
    """Console command: create empty private key files to fill in under Files."""
    root = pathlib.Path(root)
    if is_example(config):
        say("SETUP: first set panel_url and servers in config/controller.json (Files), then restart the controller and run setup again.")
        say("With SSH access to the node, the guided setup does all of this: python3 ark_setup.py inside the container.")
        return
    make_folders(root)
    todo = []
    for name, purpose in expected_keys(config, root):
        path = locate(root, name)
        if path.is_symlink():
            say(f"SETUP: secrets/{name} is a symbolic link; replace it with a regular file.")
        elif empty(path):
            if not path.exists():
                write_secret(path, "")
            todo.append((name, purpose))
    if ensure_web_key(root):
        say("SETUP: created secrets/webui.key with a random dashboard password. Read it under Files; the username is admin. Restart the controller to use it.")
    protect_keys(root)
    if todo:
        say("SETUP: open these files under Files, paste the value on the first line and save:")
        for name, purpose in todo:
            say(f"  secrets/{name}: {purpose}")
        say("Never paste keys into this console. Then run check.")
    else:
        say("SETUP: all key files are filled in. Run check to test them.")


class Report:
    def __init__(self, say):
        self.say, self.problems = say, 0

    def add(self, lines):
        for level, text in lines:
            self.problems += level == "FAIL"
            self.say(f"[{level:<4}] {text}")


def reason(exc):
    text = str(exc)
    for code, hint in (("401", "the API key is invalid or revoked"),
                       ("403", "the account has no access; check its subuser permissions and any key IP restriction"),
                       ("404", "unknown server ID, or the account is not a subuser of this server")):
        if f"HTTP {code}" in text:
            return hint
    return text or type(exc).__name__


def check_map(ctl, name, spec, probe):
    lines = []
    try:
        state = ctl.api.state(spec["id"])
        lines.append(("OK", f"{name}: panel access works; map is {state}"))
    except Exception as exc:
        return [("FAIL", f"{name}: panel access failed: {reason(exc)}")]

    verification = verification_settings(spec)
    by_panel = verification["enabled"] and verification["method"] == "pterodactyl"
    try:
        granted = set(ctl.api.permissions(spec["id"]))
        needed = {"control.start", "control.stop"} | ({"file.read"} if by_panel else set())
        if read_mode(spec) != "off":
            needed |= {"file.read", "file.read-content"} | ({"file.create"} if read_mode(spec) == "write" else set())
        if restart_mode(spec) == "on":
            needed.add("activity.read")
        backup = backup_settings(ctl.config)
        if backup["enabled"] and backup["method"] == "panel":
            needed |= {"backup.create", "backup.read"} | ({"backup.download"} if backup["verify"] else set()) | ({"backup.delete"} if backup["retain"] else set())
        if "*" in granted:
            lines.append(("WARN", f"{name}: the API account is an administrator or owner; use a dedicated subuser instead"))
        elif needed - granted:
            lines.append(("FAIL", f"{name}: missing permission(s): {', '.join(sorted(needed - granted))}"))
        else:
            lines.append(("OK", f"{name}: required permissions present"))
        if "control.console" in granted:
            lines.append(("WARN", f"{name}: Console permission is not needed; remove it to limit damage from a leaked key"))
    except Exception as exc:
        lines.append(("WARN", f"{name}: permissions could not be read: {reason(exc)}"))

    if not spec.get("rcon_host") or not spec.get("rcon_port"):
        lines.append(("FAIL", f"{name}: rcon_host and rcon_port are not set; saves and stops are refused"))
    elif state != "running":
        try:
            missing = empty(ctl.rcon.root / f"rcon.{name}.key")
        except OSError:
            missing = True
        lines.append(("FAIL", f"{name}: secrets/rcon.{name}.key is missing or empty; run setup") if missing else
                     ("SKIP", f"{name}: RCON is tested only while the map is running"))
    else:
        try:
            players = count_players(ctl.rcon.list_players(name, spec, timeout=5))
            lines.append(("OK", f"{name}: RCON works; {players} player(s) online") if players is not None else
                         ("WARN", f"{name}: RCON works, but the player list was not recognized"))
        except Exception as exc:
            lines.append(("FAIL", f"{name}: RCON failed: {reason(exc)}"))

    if ctl.config.get("health", {}).get("enabled"):
        if not spec.get("query_host") or not spec.get("query_port"):
            lines.append(("WARN", f"{name}: query_host and query_port are not set; health cannot confirm that the game responds"))
        elif state == "running":
            try:
                probe(spec["query_host"], spec["query_port"], 3)
                lines.append(("OK", f"{name}: game query responds"))
            except Exception:
                lines.append(("FAIL", f"{name}: game query does not respond on {spec['query_host']}:{spec['query_port']}"))
    if by_panel:
        directory, _, file = verification["file"].rpartition("/")
        try:
            times = {item["attributes"]["name"]: item["attributes"].get("modified_at") for item in ctl.api.list_files(spec["id"], directory)["data"]}
            if file not in times:
                lines.append(("FAIL", f"{name}: world file not found: {verification['file']}"))
            else:
                lines.append(("OK", f"{name}: world file found"))
                age = ctl.wall() - timestamp_ns(times[file]) / 1e9 if state == "running" and times[file] else 0
                if age > STALE_WORLD_SECONDS:
                    lines.append(("WARN", f"{name}: the map runs, but its world file is {int(age // 3600)} hour(s) old; check autosave and the configured file"))
        except Exception as exc:
            lines.append(("FAIL", f"{name}: world file could not be checked: {reason(exc)}"))
    return lines


def check_backup(ctl):
    """Read the status of the bridge and its watchers. Makes no backup."""
    if backup_settings(ctl.config)["method"] == "panel":
        try:
            offsite = ctl.backup.panel.offsite
            return check_rows(ctl, ctl.api.servers()) + ([offsite.check_row()] if offsite and offsite.settings() else [])
        except Exception as exc:
            return [("FAIL", f"backup limits could not be read: {reason(exc)}")]
    try:
        result = ctl.backup.request("status", timeout=15)
    except Exception as exc:
        return [("FAIL", f"backup bridge does not answer ({type(exc).__name__}); check its service, the mount and secrets/backup.key")]
    lines = [("OK", "backup bridge answers")]
    for row in result.get("watcher_scopes") or []:
        label = row.get("map") or "cluster folder"
        if not row.get("available"):
            lines.append(("FAIL", f"{label}: its backup folder cannot be read; check the watcher on the node"))
        elif not row.get("latest"):
            lines.append(("WARN", f"{label}: the watcher has no backup yet"))
        elif row.get("invalid_count"):
            lines.append(("WARN", f"{label}: {row['invalid_count']} damaged backup(s); run backup verify"))
    return lines


def run_check(ctl, root, say, *, probe, load_web=None):
    """Test the configuration without saves, power actions or changes."""
    root, config, report = pathlib.Path(root), ctl.config, Report(say)
    if is_example(config):
        report.add([("FAIL", f"config/controller.json still contains the example panel and maps; see {QUICKSTART}")])
        return False
    if empty(locate(root, "api.key")):
        report.add([("FAIL", "secrets/api.key is missing or empty; run setup")])
    else:
        maps = [(name, spec) for name, spec in ctl.servers.items() if spec.get("enabled", True)]
        if not maps:
            report.add([("WARN", "no enabled maps configured")])
        with concurrent.futures.ThreadPoolExecutor(config.get("max_parallel", 4)) as pool:
            for lines in pool.map(lambda item: check_map(ctl, *item, probe), maps):
                report.add(lines)

        try:
            findings = cluster_findings(config, ctl.api.servers())
        except Exception as exc:
            report.add([("FAIL", f"server list could not be read: {reason(exc)}")])
        else:
            report.add([(item["level"], describe(item)) for item in findings if item["code"] != "missing"])  # reported per map above

    if config.get("discord_bot", {}).get("enabled") and getattr(ctl, "bot", None):
        report.add([ctl.bot.check_row()])
    if config.get("discord", {}).get("enabled"):
        for name in config["discord"].get("destinations", {}):
            try:
                webhook_url(root / "secrets", name)
                report.add([("OK", f"secrets/discord.{name}.key contains a webhook; run discord test to send a message")])
            except Exception:
                report.add([("FAIL", f"secrets/discord.{name}.key is missing or is not a https://discord.com/api/webhooks/... address")])
    if config.get("backup", {}).get("enabled"):
        report.add(check_backup(ctl))
    protected, healthy = player_settings(config)["enabled"], config.get("health", {}).get("enabled", False)
    if not protected:
        report.add([("WARN", "players.enabled is false: a stop does not check for connected players")])
    if locate(root, "webui.json").exists() and load_web:
        try:
            enabled = load_web(root) is not None
            if enabled:
                report.add([("OK", "web dashboard configuration is valid")])
            if enabled and not (protected and healthy):
                report.add([("WARN", "the dashboard needs health.enabled and players.enabled for all its buttons")])
        except Exception as exc:
            detail = "unreadable characters" if isinstance(exc, UnicodeError) else str(exc)
            report.add([("FAIL", f"web dashboard: {detail}")])
    if not ctl.enabled:
        report.add([("INFO", "read-only mode: set enabled to true and run config reload when everything is OK")])
    say("CHECK PASSED: no problems found." if not report.problems else
        f"CHECK FAILED: {report.problems} problem(s) to fix. Nothing was changed.")
    return not report.problems


# --- Guided setup -----------------------------------------------------------

class Wizard:
    def __init__(self, root, *, ask=input, secret=getpass.getpass, say=print, core=None):
        if core is None:
            import ark_controller as core  # the controller itself also imports this module
        self.root, self.ask_raw, self.secret, self.say, self.core = pathlib.Path(root), ask, secret, say, core

    def ask(self, question, default=None, check=None):
        while True:
            answer = self.ask_raw(f"{question}{f' [{default}]' if default not in (None, '') else ''}: ").strip()
            answer = answer or (str(default) if default is not None else "")
            try:
                return check(answer) if check else answer
            except ValueError as exc:
                self.say(f"  {exc}")

    def yes(self, question, default=True):
        answer = self.ask_raw(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not answer else answer in ("y", "yes", "j", "ja")

    def hidden(self, question, existing):
        """Return a new secret, or None to keep the existing one."""
        while True:
            value = self.secret(f"{question}{' (Enter keeps the current one)' if existing else ''}: ").strip()
            if value or existing:
                return value or None
            self.say("  A value is required.")

    @staticmethod
    def port(value):
        if not value.isdigit() or not 1 <= int(value) <= 65535:
            raise ValueError("Enter a port from 1 to 65535.")
        return int(value)

    @staticmethod
    def private_host(value):
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", value):
                raise ValueError("Enter an IP address or host name.") from None
            return value
        if not address.is_private or address.is_unspecified:
            raise ValueError("Use a private address, such as 10.x, 172.16-31.x or 192.168.x.")
        return value

    def run(self):
        self.say("ARK Cluster Controller setup. Nothing is saved until the end; press Ctrl+C to cancel.\n")
        adopt(self.root, self.say)
        path = locate(self.root, "controller.json")
        original = path.read_bytes()
        try:
            current = self.core.ConfigStore.decode(original)
        except ValueError as exc:
            self.say(f"Repair config/controller.json first: {exc}")
            return False
        config = copy.deepcopy(current)
        if is_example(config):
            config["servers"], config["enabled"] = {}, False
            config.pop("groups", None)
        files = {}
        with tempfile.TemporaryDirectory() as scratch:  # private; only for testing new secrets
            scratch = pathlib.Path(scratch)
            self.panel(config, is_example(current), files, scratch)
            self.maps(config, files, scratch)
        self.options(config, files)

        self.core.validate_config(config)
        self.say(f"\nReady to save: {len(config['servers'])} map(s): {', '.join(config['servers']) or 'none'}")
        if not self.yes("Save this configuration?"):
            self.say("Nothing was saved.")
            return False
        if path.read_bytes() != original:
            self.say("config/controller.json was changed meanwhile. Nothing was saved; run the setup again.")
            return False
        for name, value in files.items():
            if name.endswith(".key"):
                write_secret(locate(self.root, name), value)
            else:
                replace(locate(self.root, name), (json.dumps(value, indent=2) + "\n").encode(), 0o644)
        replace(locate(self.root, "controller.json.previous"), original, 0o600)
        replace(path, (json.dumps(config, indent=2) + "\n").encode(), 0o644)
        protect_keys(self.root)
        created = ensure_web_key(self.root)
        self.say("Saved.\n")
        if created:
            self.say("Dashboard login: username admin; the password is in secrets/webui.key.\n")
        self.finish(config)
        return True

    def panel(self, config, example, files, scratch):
        existing = not empty(locate(self.root, "api.key"))
        default = None if example else config["panel_url"]
        while True:
            url = self.ask("Panel address, for example https://panel.example.com", default).rstrip("/")
            key = self.hidden("Client API key of the dedicated account (hidden)", existing)
            text = key or (locate(self.root, "api.key")).read_text(encoding="utf-8").strip()
            (scratch / "api.key").write_text(text, encoding="utf-8")
            try:
                self.api = self.core.ApiClient(url, scratch / "api.key")
                self.available = self.api.servers()
            except Exception as exc:
                self.say(f"  Could not connect: {reason(exc)}. Try again.\n")
                default = url
                continue
            break
        config["panel_url"] = url
        if key:
            files["api.key"] = key

    def maps(self, config, files, scratch):
        own = os.environ.get("P_SERVER_UUID", "")
        servers = [item for item in self.available if not own or item.get("uuid") != own]
        known = {spec["id"]: name for name, spec in config["servers"].items()}
        if not servers:
            self.say("  This account sees no servers. Add it as a subuser to every map and run the setup again.")
            return
        self.say("\nServers this account can manage:")
        for number, item in enumerate(servers, 1):
            note = f" (configured as {known[item['identifier']]})" if item["identifier"] in known else ""
            self.say(f"  {number}. {item['name']} [{item['identifier']}]{note}")

        def numbers(value):
            chosen = [x for x in re.split(r"[,\s]+", value) if x]
            if any(not x.isdigit() or not 1 <= int(x) <= len(servers) for x in chosen):
                raise ValueError(f"Enter numbers from 1 to {len(servers)}, separated by commas.")
            if not chosen and not known:
                raise ValueError("Choose at least one map.")
            return list(dict.fromkeys(int(x) for x in chosen))

        for number in self.ask("Which are ARK maps to add or change? Numbers, separated by commas", check=numbers):
            self.one_map(config, files, scratch, servers[number - 1], known)

    def one_map(self, config, files, scratch, item, known):
        sid = item["identifier"]
        self.say(f"\n{item['name']}")
        alias = known.get(sid)
        if not alias:
            slug = re.sub(r"[^a-z0-9]+", "-", item["name"].lower()).strip("-")

            def unused(value):
                if not self.core.valid_name(value):
                    raise ValueError("Use lowercase letters, digits, - or _; not all.")
                if value in config["servers"] or value in config.get("groups", {}):
                    raise ValueError("This name is already in use.")
                return value
            alias = self.ask("  Short name", slug, unused)
        spec = config["servers"].get(alias, {"id": sid, "save_command": "saveworld", "enabled": True})
        host = spec.get("rcon_host") or next((x for x in item["addresses"] if self.core.RconClient.private_address(x)), None)
        existing = not empty(locate(self.root, f"rcon.{alias}.key"))
        while True:
            spec["rcon_host"] = self.ask("  RCON address (private)", host, self.private_host)
            spec["rcon_port"] = self.ask("  RCON port (TCP)", spec.get("rcon_port", 27020), self.port)
            password = self.hidden("  RCON password, the server admin password (hidden)", existing)
            text = password or (locate(self.root, f"rcon.{alias}.key")).read_text(encoding="utf-8").strip()
            (scratch / f"rcon.{alias}.key").write_text(text, encoding="utf-8")
            try:
                if self.api.state(sid) != "running":
                    self.say("  The map is not running, so RCON is not tested now. Run check later.")
                    break
                self.core.RconClient(scratch).list_players(alias, spec, timeout=5)
                self.say("  RCON works.")
                break
            except Exception as exc:
                self.say(f"  Test failed: {reason(exc)}.")
                if not self.yes("  Enter the RCON details again?"):
                    break
                host = spec["rcon_host"]
        if password:
            files[f"rcon.{alias}.key"] = password
        query = self.ask("  Query port (UDP) for health monitoring; Enter to skip", spec.get("query_port", ""),
                         lambda value: self.port(value) if value else None)
        if query:
            spec["query_host"], spec["query_port"] = spec.get("query_host") or spec["rcon_host"], query
        config["servers"][alias] = spec

    def options(self, config, files):
        self.say("")
        if self.yes("Check for online players before a stop, and monitor map health? Recommended"):
            config.setdefault("players", {})["enabled"] = True
            config.setdefault("health", {})["enabled"] = True
        if not config.get("discord", {}).get("enabled") and self.yes("Send notifications to Discord?", False):
            while True:
                url = self.hidden("  Webhook URL (hidden)", False)
                try:
                    files["discord.ops.key"] = webhook_url(None, None, text=url)
                    break
                except ValueError:
                    self.say("  This is not a https://discord.com/api/webhooks/... address.")
            discord = config.setdefault("discord", {})
            discord["enabled"] = True
            discord.setdefault("destinations", {})["ops"] = list(DISCORD_EVENTS)
        if not web_enabled(self.root) and self.yes("Enable the web dashboard? This needs an HTTPS reverse proxy", False):
            def origin(value):
                url = urllib.parse.urlsplit(value.rstrip("/"))
                if url.scheme != "https" or not url.hostname or url.path or url.query or url.username:
                    raise ValueError("Enter only https://name or https://name:port.")
                return f"https://{url.netloc.lower().removesuffix(':443')}"
            address = self.ask("  Address you open in the browser, for example https://ark.example.com", check=origin)
            port = self.ask("  Controller port; must be an allocation of this server", os.environ.get("SERVER_PORT", 65004), self.port)
            client = self.ask("  Private IPv4 address of the proxy", check=lambda value: str(ipaddress.IPv4Address(self.private_host(value))))
            files["webui.json"] = {"enabled": True, "bind": "0.0.0.0", "port": port, "origin": address, "allowed_clients": [client]}

    def finish(self, config):
        core = self.core
        api = core.ApiClient(config["panel_url"], locate(self.root, "api.key"))
        ctl = core.Controller(config, api, rcon=core.RconClient(self.root / "secrets"), log=self.say)
        from ark_web import load_settings
        run_check(ctl, self.root, self.say, probe=core.a2s_probe, load_web=load_settings)
        self.say("\nNext: restart the controller in the panel and run check in its console. "
                 + ("The controller is live: run update prepare before the restart, so the maps keep running." if config.get("enabled")
                    else "It stays read-only until you set enabled to true in config/controller.json and run config reload."))


def main():
    if not sys.stdin.isatty():
        raise SystemExit("Run this in a terminal: docker exec -it CONTROLLER_UUID python3 ark_setup.py")
    try:
        raise SystemExit(0 if Wizard(ROOT).run() else 1)
    except LayoutError as exc:
        raise SystemExit(f"FILE LOCATION ERROR: {exc}. Nothing was saved.") from None
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\nCancelled. Nothing was saved.") from None

