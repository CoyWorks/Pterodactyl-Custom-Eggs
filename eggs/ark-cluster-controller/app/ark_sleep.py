# SPDX-License-Identifier: GPL-3.0-only
"""Stop maps on which nobody has played for a while, so they use no memory or CPU.

It uses the normal stop with its own player check, save and backup policy. An unknown number of
players always counts as somebody online. A map wakes with the normal start action.
"""
import threading

LOWEST, HIGHEST = 15, 1440  # minutes
TICK_SECONDS = 30
FRESH_SECONDS = 180  # a count that is older says nothing about now
RETRY_SECONDS = 1800
HELD = ("keep-on", "paused")


def sleep_minutes(spec):
    """Minutes without players before a map stops, or None."""
    value = spec.get("sleep_after_minutes")
    if value is not None and (type(value) is not int or not LOWEST <= value <= HIGHEST):
        raise ValueError(f"sleep_after_minutes must be a whole number from {LOWEST} to {HIGHEST}")
    return value


class Sleep:
    def __init__(self, ctl, monitor, scheduler, store=None):
        self.ctl, self.monitor, self.scheduler, self.store = ctl, monitor, scheduler, store
        self.empty = {}  # alias -> {"revision", "since"}: nobody seen since this time
        self.retry = {}  # alias -> time before which a failed stop is not tried again
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-sleep", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()

    def loop(self):
        while not self.stop_event.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception as exc:
                self.ctl.say(f"Sleep check failed ({type(exc).__name__}); maps stay as they are.")

    def idle(self, alias, record, now):
        """Seconds without players, or None when that is not certain."""
        spec, revision = self.ctl.servers[alias], self.ctl.map_intent_versions([alias])
        fresh = record.get("spec") == spec and now - record.get("players_time", float("-inf")) <= FRESH_SECONDS
        if not fresh or record.get("panel_state") != "running" or record.get("players") != 0:
            self.empty.pop(alias, None)
            return None
        seen = self.empty.get(alias)
        if not seen or seen["revision"] != revision:
            seen = self.empty[alias] = {"revision": revision, "since": record["players_time"]}
        return now - seen["since"]

    def tick(self):
        with self.monitor.lock:
            records = {alias: dict(record) for alias, record in self.monitor.records.items()}
        now = self.ctl.clock()
        for alias, spec in list(self.ctl.servers.items()):
            minutes = sleep_minutes(spec)
            if minutes is None or not spec.get("enabled", True):
                self.empty.pop(alias, None)
                continue
            seconds = self.idle(alias, records.get(alias, {}), now)
            if seconds is not None and seconds >= minutes * 60 and now >= self.retry.get(alias, float("-inf")):
                self.sleep(alias, minutes, now)

    def sleep(self, alias, minutes, now):
        if not self.ctl.lock.acquire(blocking=False):
            return  # something else is going on; look again at the next tick
        try:
            busy = any(alias in job["names"] for job in self.scheduler.pending.values())
            if self.stop_event.is_set() or not self.ctl.enabled or self.ctl.reserved() or busy or self.scheduler.mode() in HELD:
                return
            self.ctl.say(f"{alias}: nobody online for {minutes} minutes; saving and stopping the map.")
            if self.ctl.run("stop", [alias], source="sleep"):
                self.retry.pop(alias, None)
                self.ctl.emit("map_asleep", map=alias)
            else:
                self.retry[alias] = now + RETRY_SECONDS
            self.empty.pop(alias, None)
        finally:
            self.ctl.lock.release()

    def set(self, alias, minutes):
        def edit(config):
            if alias not in config["servers"]:
                raise ValueError("Unknown map")
            spec = config["servers"][alias]
            if minutes is None:
                spec.pop("sleep_after_minutes", None)
            else:
                spec["sleep_after_minutes"] = minutes
        self.store.change(edit)

    def view(self):
        return [{"map": alias, "minutes": sleep_minutes(spec), "asleep": self.ctl.asleep(alias)}
                for alias, spec in self.ctl.servers.items() if spec.get("enabled", True)]

    def show(self):
        for row in self.view():
            rule = f"stops after {row['minutes']} minutes without players" if row["minutes"] else "never stops by itself"
            self.ctl.say(f"{row['map']}: {rule}{'; asleep now' if row['asleep'] else ''}")
        if self.scheduler.mode() in HELD:
            self.ctl.say(f"Held back by the mode {self.scheduler.mode()}.")
