# SPDX-License-Identifier: GPL-3.0-only
"""Edit and show schedules and the operating mode. Running them is the work of ark_maintenance.Scheduler."""
import datetime as dt
import re

from ark_maintenance import DISRUPTIVE, MODES, goes_on, mode_settings, next_allowed, player_settings, real_action, schedule_settings

LONGEST_MODE_DAYS = 365
RESULTS = {"claimed": "due", "deferred": "waiting for players", "countdown": "countdown", "completed": "done", "failed": "failed or refused", "skipped": "skipped"}


def free_name(taken, wanted):
    base = re.sub(r"[^a-z0-9_-]+", "-", wanted.lower()).strip("-")[:60] or "schedule"
    name, number = base, 2
    while name in taken:
        name, number = f"{base}-{number}", number + 1
    return name


def shifted(days):
    return sorted(day % 7 + 1 for day in days)


class Schedules:
    def __init__(self, ctl, store, scheduler):
        self.ctl, self.store, self.scheduler = ctl, store, scheduler

    def change(self, edit):
        def run(config):
            section = config.setdefault("scheduler", {})
            section.setdefault("schedules", [])
            edit(config, section)
        self.store.change(run)

    def guard(self, config, action):
        if real_action({"action": action}) in DISRUPTIVE and not player_settings(config)["enabled"]:
            raise ValueError("Stop, restart and update by schedule need the player check; set players.enabled to true first")

    @staticmethod
    def check(config, item):
        """A clear error before the schedule has a name."""
        try:
            schedule_settings({**config, "scheduler": {"schedules": [{"name": "new", **item}]}})
        except ValueError as exc:
            raise ValueError(str(exc).removeprefix("new: ").capitalize()) from None

    @staticmethod
    def add(section, item):
        first = not section["schedules"]
        item["name"] = free_name({x["name"] for x in section["schedules"]}, f"{item['target']}-{item['action']}-{item['time'].replace(':', '')}")
        section["schedules"].append(item)
        if first:
            section["enabled"] = True  # nothing else can start to run by this

    def save(self, name, action, target, time, days, zone, online=None):
        """A new schedule without a name, or a changed one."""
        def edit(config, section):
            self.guard(config, action)
            item = {"action": action, "target": target, "time": time, "timezone": zone, "days": sorted(days) if isinstance(days, list) else days, "enabled": True}
            if online is not None and real_action(item) in DISRUPTIVE:
                item["when_online"] = online
            self.check(config, item)
            if name is None:
                self.add(section, item)
                return
            old = self.find(section, name)
            item.update(name=name, enabled=old.get("enabled", True))
            section["schedules"][section["schedules"].index(old)] = item
        self.change(edit)

    def hours(self, target, opens, closes, days, zone, online=None):
        """Opening hours: a start and a stop. After midnight, the stop falls on the next day."""
        if opens == closes:
            raise ValueError("Opening and closing time must differ")

        def edit(config, section):
            self.guard(config, "stop")
            start = {"action": "start", "target": target, "time": opens, "timezone": zone, "days": days, "enabled": True}
            self.check(config, start)
            stop = {**start, "action": "stop", "time": closes, **({"when_online": online} if online is not None else {})}
            self.check(config, stop)
            self.add(section, {**start, "days": sorted(days)})
            self.add(section, {**stop, "days": sorted(days) if closes > opens else shifted(days)})
        self.change(edit)

    @staticmethod
    def find(section, name):
        found = next((item for item in section["schedules"] if item.get("name") == name), None)
        if not found:
            raise ValueError("Unknown schedule")
        return found

    def toggle(self, name, on):
        self.change(lambda config, section: self.find(section, name).update(enabled=on))

    def remove(self, name):
        self.change(lambda config, section: section["schedules"].remove(self.find(section, name)))

    def switch(self, on):
        self.change(lambda config, section: section.update(enabled=on))

    def mode(self, name, days=None):
        if name not in MODES or days is not None and (type(days) is not int or not 1 <= days <= LONGEST_MODE_DAYS) or name == "normal" and days:
            raise ValueError(f"Use {', '.join(MODES)}; the others with 1 to {LONGEST_MODE_DAYS} days")
        until = dt.datetime.fromtimestamp(self.scheduler.wall() + days * 86400, dt.timezone.utc).replace(microsecond=0).isoformat() if days else None
        self.change(lambda config, section: section.update(mode={"name": name, "until": until}))
        self.ctl.emit("mode_changed", mode=name)

    def view(self):
        config = self.ctl.config
        settings, now = schedule_settings(config), dt.datetime.fromtimestamp(self.scheduler.wall(), dt.timezone.utc)
        last = {}
        for key, value in dict(self.scheduler.history).items():
            name = value.get("schedule") or key.split(":")[0]
            if value["at"] > last.get(name, {"at": 0})["at"]:
                last[name] = value
        running = settings["enabled"] and self.ctl.enabled and not self.scheduler.failed
        rows = []
        for item in settings["schedules"]:
            due = next_allowed(item, now, config) if running and item.get("enabled", True) else None
            before = last.get(item["name"])
            rows.append({**{key: item[key] for key in ("name", "action", "target", "time", "days", "timezone")}, "enabled": item.get("enabled", True),
                         "online": ("continue" if goes_on(item, config) else "skip") if real_action(item) in DISRUPTIVE else None,
                         "next": due.timestamp() if due else None,
                         "last": {"at": before["at"], "result": RESULTS[before["status"]], "reason": before.get("reason", ""), "status": before["status"]} if before else None})
        waiting = [{"name": job["schedule"]["name"], "action": job["schedule"]["action"], "maps": list(job["names"]), "until": job["deadline"],
                    "countdown": job["countdown"] is not None, "online": "continue" if goes_on(job["schedule"], config) else "skip"} for job in list(self.scheduler.pending.values())]
        mode = mode_settings(config)
        return {"enabled": settings["enabled"], "failed": self.scheduler.failed, "rows": rows, "waiting": waiting, "players": player_settings(config)["enabled"],
                "patience": player_settings(config)["max_defer_seconds"],
                "mode": {"name": self.scheduler.mode(), "until": mode["until"].timestamp() if mode["until"] and self.scheduler.mode() != "normal" else None},
                "targets": ["all", *config["servers"], *config.get("groups", {})]}

    def command(self, parts):
        """Console: schedule mode NAME [DAYSd]. False when this is another command."""
        if parts[:1] != ["mode"]:
            return False
        if len(parts) == 1:
            view = self.view()["mode"]
            until = f" until {dt.datetime.fromtimestamp(view['until'], dt.timezone.utc):%Y-%m-%d %H:%M} UTC" if view["until"] else ""
            self.ctl.say(f"Mode: {view['name']}{until} ({MODES[view['name']]['text']})")
            return True
        days = re.fullmatch(r"([0-9]{1,3})d", parts[2]) if len(parts) == 3 else None
        if len(parts) > 3 or len(parts) == 3 and not days:
            raise ValueError(f"Use schedule mode {'|'.join(MODES)} [DAYSd], for example schedule mode away 7d")
        self.mode(parts[1], int(days[1]) if days else None)
        return self.command(["mode"])

