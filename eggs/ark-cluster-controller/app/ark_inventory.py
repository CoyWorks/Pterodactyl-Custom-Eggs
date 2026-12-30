# SPDX-License-Identifier: GPL-3.0-only
"""Compare the servers in the panel with the configured maps. Read-only.

Nothing is added, started or changed here. Start commands can contain passwords, so they are
reduced to a few facts immediately and never stored, shown or logged.
"""
import os
import re
import threading

FIRST_SCAN_SECONDS = 20
INTERVAL_SECONDS = 900
MISSING_SCANS = 2  # one incomplete answer is not a missing map
HIDDEN = "[hidden]"  # how the panel masks values without the Startup permission


def discovery_enabled(config):
    value = config.get("discovery", True)
    if type(value) is not bool:
        raise ValueError("discovery must be a boolean")
    return value


def startup_facts(command):
    """Facts from a start command. None means unknown, an empty string means not set."""
    text = command if isinstance(command, str) else ""
    masked = HIDDEN in text or not text
    kind = "ase" if "ShooterGameServer" in text else "asa" if "ArkAscendedServer" in text else "unknown"

    def value(pattern):
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            return None if masked or kind != "ase" else ""
        found = match[1].strip("\"'")
        return None if not found or any(x in found for x in (HIDDEN, "$", "{", "[")) else found

    def port(name):
        found = value(rf"(?<![a-z]){name}=([^\s?\"'&;]+)")
        return int(found) if found and found.isdigit() and 1 <= int(found) <= 65535 else None

    return {"kind": kind, "map": value(r"ShooterGameServer(?:\.exe)?[\"']?\s+([^\s?;&]+)") or None,
            "cluster": value(r"-clusterid=([^\s;&]+)"), "folder": value(r"-ClusterDirOverride=([^\s;&]+)"),
            "port": port("Port"), "query_port": port("QueryPort"), "rcon_port": port("RCONPort")}


def classify(config, servers, own=""):
    """Panel servers and configured maps as rows with one state each."""
    known = {spec["id"]: (alias, spec) for alias, spec in config["servers"].items()}
    rows, seen = [], set()
    for item in servers:
        sid, kind = item["identifier"], item.get("facts", {}).get("kind", "unknown")
        seen.add(sid)
        if own and item.get("uuid") == own:
            continue
        alias, spec = known.get(sid, (None, None))
        state = (("managed" if spec.get("enabled", True) else "disabled") if alias else
                 {"ase": "new", "asa": "unsupported"}.get(kind, "other"))
        rows.append({"id": sid, "alias": alias, "name": item["name"], "state": state})
    rows += [{"id": sid, "alias": alias, "name": None, "state": "missing"} for sid, (alias, _) in known.items() if sid not in seen]
    return rows


def cluster_findings(config, servers):
    """Compare the maps with each other. Levels: FAIL, WARN, SKIP (cannot be checked) and OK."""
    visible = {item["identifier"]: item for item in servers}
    maps = {alias: spec for alias, spec in config["servers"].items() if spec.get("enabled", True)}
    found = []

    def add(code, level, aliases, text, fix=""):
        found.append({"code": code, "level": level, "maps": sorted(aliases), "text": text, "fix": fix})

    present = {}
    for alias, spec in maps.items():
        item = visible.get(spec["id"])
        if item is None:
            add("missing", "FAIL", [alias], "not visible to the API account",
                "check whether the server still exists and the account is still a subuser")
            continue
        present[alias] = {**startup_facts(None), **item.get("facts", {}), "node": item.get("node"), "ip": item.get("ip"),
                          "port": item.get("facts", {}).get("port") or item.get("port")}
        for key, label in (("suspended", "suspended"), ("installing", "being installed"), ("transferring", "being moved to another node")):
            if item.get(key):
                add(key, "WARN", [alias], f"{label} in the panel", "wait until this is finished before you use the map")
        if present[alias]["kind"] == "asa":
            add("kind", "FAIL", [alias], "runs ARK: Survival Ascended, which this controller does not support", "remove this map")

    for prefix, label in (("rcon", "RCON"), ("query", "query")):
        used = {}
        for alias, spec in maps.items():
            if spec.get(f"{prefix}_host"):
                used.setdefault((spec[f"{prefix}_host"].lower().rstrip("."), spec[f"{prefix}_port"]), []).append(alias)
        for aliases in used.values():
            if len(aliases) > 1:
                add(f"{prefix}-duplicate", "FAIL", aliases, f"use the same {label} address and port",
                    f"set the real {label} port of each map; otherwise a command can reach the wrong map")
        for alias, facts in present.items():
            real, configured = facts.get(f"{prefix}_port"), maps[alias].get(f"{prefix}_port")
            if real and configured and real != configured:
                add(f"{prefix}-drift", "WARN", [alias], f"the configured {label} port differs from the start command", "compare both ports")

    # ARK also uses the UDP port directly above the game port.
    taken = {}
    for alias, facts in present.items():
        ports = {facts["port"], facts["port"] + 1} if facts["port"] else set()
        if facts["query_port"] in ports:
            add("port-overlap", "FAIL", [alias], "the query port is the game port or the port directly above it", "choose another query port")
        for number in ports | ({facts["query_port"]} if facts["query_port"] else set()):
            taken.setdefault((facts["node"], facts["ip"], number), set()).add(alias)
    for aliases in sorted({tuple(sorted(x)) for x in taken.values() if len(x) > 1}):
        add("port-conflict", "FAIL", aliases, "use overlapping game or query ports (ARK also uses the game port + 1)", "leave one port free between game ports")

    for alias, facts in present.items():
        world = maps[alias].get("save_verification", {}).get("file", "").rpartition("/")[2].removesuffix(".ark")
        if maps[alias].get("save_verification", {}).get("enabled") and facts["map"] and world and world.lower() != facts["map"].lower():
            add("world", "WARN", [alias], "the save file to verify belongs to another map than the start command", "correct save_verification.file")

    ase = {alias: facts for alias, facts in present.items() if facts["kind"] != "asa"}
    if len(ase) > 1:
        unknown = [alias for alias, facts in ase.items() if facts["cluster"] is None]
        ids = {facts["cluster"] for facts in ase.values() if facts["cluster"] is not None}
        folders = {facts["folder"] for facts in ase.values() if facts["folder"] is not None}
        if len(ids) > 1:
            add("cluster-id", "FAIL", set(ase) - set(unknown), "do not have the same cluster ID, so travel between them fails", "use one clusterid in all start commands")
        elif ids == {""}:
            add("cluster-id", "WARN", set(ase) - set(unknown), "have no cluster ID; travel between them is not possible", "add the same clusterid to all start commands")
        elif ids and not unknown:
            add("cluster-id", "OK", ase, "use the same cluster ID")
        if ids - {""}:
            if len(folders) > 1:
                add("cluster-folder", "WARN", ase, "have different transfer folders in their start commands", "use the same ClusterDirOverride and mount everywhere")
            elif folders == {""}:
                add("cluster-folder", "WARN", ase, "have no shared transfer folder in their start commands", "set ClusterDirOverride to a shared mount")
        if unknown:
            add("cluster-unknown", "SKIP", unknown, "cluster settings are hidden or not in the start command",
                "give the API account Startup > Read to check them")
        add("cluster-storage", "SKIP", ase, "the panel cannot show whether the transfer folder is the same storage; test with an item of little value")
    return found


def describe(item):
    return f"{', '.join(item['maps'])}: {item['text']}" + (f"; {item['fix']}" if item["fix"] else "")


class Inventory:
    """Repeats the comparison and reports each change once."""

    def __init__(self, ctl, *, own=None):
        self.ctl = ctl
        self.own = os.environ.get("P_SERVER_UUID", "") if own is None else own
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.servers, self.at, self.failing = None, None, False
        self.absent, self.problems = {}, {}
        self.stop_event = threading.Event()

    def start(self):
        threading.Thread(target=self.loop, name="ark-inventory", daemon=True).start()

    def close(self):
        self.stop_event.set()

    def loop(self):
        delay = FIRST_SCAN_SECONDS
        while not self.stop_event.wait(delay):
            delay = INTERVAL_SECONDS
            try:
                if discovery_enabled(self.ctl.config):
                    self.scan()
            except Exception:
                self.ctl.say("Discovery failed unexpectedly; retrying later.")

    def scan(self, *, manual=False):
        """Read the panel once. A failure keeps the previous result and never marks a map as missing."""
        with self.scan_lock:
            try:
                servers = self.ctl.api.servers()
            except Exception as exc:
                if manual or not self.failing:
                    self.ctl.say(f"Discovery could not read the server list ({type(exc).__name__}). Nothing was changed.")
                with self.lock:
                    self.failing = True
                return False
            if self.stop_event.is_set():
                return False
            with self.lock:
                self.servers, self.at, self.failing = servers, self.ctl.wall(), False
            self.report(servers)
            return True

    def report(self, servers):
        config = self.ctl.config
        rows = classify(config, servers, self.own)
        for row in rows:
            if row["state"] == "new" and self.ctl.journal.first_time("server", row["id"]):
                self.ctl.say(f"NEW ARK SERVER: {row['name']} [{row['id']}] is not managed. To add it: discover import {row['id']} NAME")
                self.ctl.emit("map_discovered", server=re.sub(r"[^\w .:()\[\]#-]", "", row["name"])[:60])
        missing = {row["alias"] for row in rows if row["state"] == "missing" and config["servers"][row["alias"]].get("enabled", True)}
        for alias in missing:
            self.absent[alias] = self.absent.get(alias, 0) + 1
            if self.absent[alias] == MISSING_SCANS:
                self.ctl.emit("map_missing", map=alias, reason="not visible to the API account")
        for alias in set(self.absent) - missing:
            if self.absent.pop(alias) >= MISSING_SCANS and alias in config["servers"]:
                self.ctl.emit("map_found", map=alias)
        # A missing map has its own event above.
        problems = {(x["code"], tuple(x["maps"])): x for x in cluster_findings(config, servers) if x["level"] == "FAIL" and x["code"] != "missing"}
        for key in problems.keys() - self.problems.keys():
            self.ctl.emit("cluster_problem", maps=list(key[1]), reason=problems[key]["text"])
        for key in self.problems.keys() - problems.keys():
            self.ctl.emit("cluster_recovered", maps=list(key[1]), reason=self.problems[key]["text"])
        self.problems = problems

    def view(self):
        """Current result for the dashboard, recalculated for the active configuration."""
        with self.lock:
            servers, at, failing = self.servers, self.at, self.failing
        config = self.ctl.config
        if servers is None:
            return {"at": None, "failing": failing, "rows": [], "findings": [], "memory": {}}
        limits = {item["identifier"]: item.get("memory") for item in servers}
        return {"at": at, "failing": failing, "rows": classify(config, servers, self.own), "findings": cluster_findings(config, servers),
                "memory": {alias: limits.get(spec["id"]) for alias, spec in config["servers"].items()}}

    def show(self):
        if not self.scan(manual=True):
            return
        labels = {"managed": "managed", "disabled": "configured, disabled", "missing": "MISSING in the panel", "new": "NEW ARK server",
                  "unsupported": "ARK: Survival Ascended, not supported", "other": "not recognized as ARK"}
        rows = self.view()["rows"]
        for state in labels:
            for row in (x for x in rows if x["state"] == state):
                self.ctl.say(f"[{row['id']}] {row['alias'] or row['name']}: {labels[state]}" + (f" ({row['name']})" if row["alias"] and row["name"] else ""))
        if any(row["state"] == "new" for row in rows):
            self.ctl.say("To add a new server: discover import ID NAME. It is added disabled; no map is started.")
        self.ctl.say("Compare the maps with each other: check")

    def proposal(self, sid, private):
        """Settings for a new map, as far as the panel shows them."""
        with self.lock:
            item = next((x for x in self.servers or [] if x["identifier"] == sid), None)
        if item is None or (self.own and item.get("uuid") == self.own):
            raise ValueError("Unknown server ID; run discover first")
        facts = item.get("facts", {})
        if facts.get("kind") == "asa":
            raise ValueError("ARK: Survival Ascended is not supported")
        if facts.get("kind") != "ase":
            raise ValueError("This server is not recognized as ARK. If you are sure, use map add NAME ID")
        spec = {"id": sid, "save_command": "saveworld", "enabled": False}
        host = next((address for address in item.get("addresses", []) if private(address)), None)
        for prefix in ("rcon", "query"):
            if host and facts.get(f"{prefix}_port"):
                spec[f"{prefix}_host"], spec[f"{prefix}_port"] = host, facts[f"{prefix}_port"]
        return spec
