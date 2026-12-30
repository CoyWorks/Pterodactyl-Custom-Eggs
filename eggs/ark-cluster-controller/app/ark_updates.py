# SPDX-License-Identifier: GPL-3.0-only
"""Notice newer controller releases on GitHub. Never downloads or installs anything."""
import json
import re
import threading
import urllib.request

from ark_integrations import CONTROLLER_VERSION, USER_AGENT, RejectRedirect

REPOSITORY = "CoyWorks/Pterodactyl-Custom-Eggs"
# Release tags name the egg, because the repository can host several eggs.
TAG_PREFIX = "ark-cluster-controller-"
BUNDLE = "ark-cluster-controller.tar.gz"
VERSION = re.compile(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:-(?:rc\.(\d{1,6})|(dev)))?")
FIRST_CHECK_SECONDS = 30
INTERVAL_SECONDS = 24 * 3600
MAX_BYTES = 4 * 1024 * 1024


def update_check_enabled(config):
    value = config.get("update_check", True)
    if type(value) is not bool:
        raise ValueError("update_check must be a boolean")
    return value


def version_key(text):
    """Sortable version, or None. Order: development build, release candidate, release."""
    match = VERSION.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    candidate, development = match.group(4, 5)
    return (*map(int, match.group(1, 2, 3)), not (candidate or development), -1 if development else int(candidate or 0))


def newest_release(releases, current):
    """Newest published version of this egg above current, or None.

    Stable versions only hear about stable releases; candidates also about candidates.
    """
    running = version_key(current)
    if running is None or not isinstance(releases, list):
        raise ValueError("Unexpected release data")
    best = None
    for item in releases:
        if not isinstance(item, dict) or item.get("draft") is not False:
            continue
        tag = item.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith(TAG_PREFIX + "v"):
            continue
        key = version_key(tag[len(TAG_PREFIX):])
        if key is None:
            continue
        stable = key[3] and item.get("prerelease") is False
        if not stable and running[3]:
            continue
        assets = item.get("assets")
        if not isinstance(assets, list) or not any(isinstance(x, dict) and x.get("name") == BUNDLE for x in assets):
            continue  # files are not published yet
        if key > running and (best is None or key > best[0]):
            best = (key, tag[len(TAG_PREFIX):])
    return best[1] if best else None


class UpdateChecker:
    def __init__(self, ctl, *, current=CONTROLLER_VERSION, opener=None):
        self.ctl, self.current = ctl, current
        self.opener = opener or urllib.request.build_opener(RejectRedirect())
        self.stop_event = threading.Event()
        self.failing = False
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self.loop, name="ark-updates", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()  # daemon thread; never delay a shutdown for GitHub

    def loop(self):
        delay = FIRST_CHECK_SECONDS
        while not self.stop_event.wait(delay):
            delay = INTERVAL_SECONDS
            try:
                if update_check_enabled(self.ctl.config):
                    self.check()
            except Exception:
                self.ctl.say("Update check failed unexpectedly; retrying tomorrow.")

    def fetch(self):
        request = urllib.request.Request(
            f"https://api.github.com/repos/{REPOSITORY}/releases?per_page=100",
            headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
        with self.opener.open(request, timeout=10) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Release list too large")
        return json.loads(raw)

    def check(self, *, manual=False):
        try:
            found = newest_release(self.fetch(), self.current)
        except Exception as exc:
            if manual or not self.failing:
                self.ctl.say(f"Update check failed ({type(exc).__name__}). The controller keeps working normally.")
            self.failing = True
            return None
        self.failing = False
        if self.stop_event.is_set():
            return None
        previous, self.ctl.update_available = self.ctl.update_available, found
        if found and (manual or found != previous):
            self.ctl.say(f"UPDATE AVAILABLE: {found} (running v{self.current}). "
                         f"Changes: https://github.com/{REPOSITORY}/releases/tag/{TAG_PREFIX}{found}")
            self.ctl.say(f"To install: set Controller version to {found} under Startup, run update prepare, then Reinstall and Start.")
        elif manual:
            self.ctl.say(f"No newer version available (running v{self.current}).")
        if found and found != previous:
            self.ctl.emit("update_available", version=found)
        return found
