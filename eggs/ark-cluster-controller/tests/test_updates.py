import io
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import paths
import ark_updates
from ark_updates import BUNDLE, TAG_PREFIX, UpdateChecker, newest_release, version_key


def release(version, *, pre=False, draft=False, assets=(BUNDLE,), prefix=TAG_PREFIX):
    return {"tag_name": prefix + version, "prerelease": pre, "draft": draft, "assets": [{"name": x} for x in assets]}


class Opener:
    def __init__(self, data):
        self.data, self.requests = data, []

    def open(self, request, timeout):
        self.requests.append(request)
        if isinstance(self.data, Exception):
            raise self.data
        return io.BytesIO(self.data if isinstance(self.data, bytes) else json.dumps(self.data).encode())


class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.said, self.events = [], []
        self.ctl = SimpleNamespace(config={}, update_available=None, say=self.said.append,
                                   emit=lambda kind, **data: self.events.append((kind, data)))

    def checker(self, data, current="0.5.0"):
        return UpdateChecker(self.ctl, current=current, opener=Opener(data))

    def test_version_order(self):
        order = ["0.5.0-dev", "0.5.0-rc.2", "0.5.0-rc.10", "0.5.0", "0.5.1-rc.1", "0.9.0", "0.10.0", "1.0.0"]
        self.assertEqual(sorted(reversed(order), key=version_key), order)
        for bad in ("0.5", "v0.5.0-dev.1", "main", "0.5.0-rc.1x", None, "0.5.0\n"):
            self.assertIsNone(version_key(bad))
        self.assertIsNotNone(version_key(ark_updates.CONTROLLER_VERSION))  # the check must work for this build

    def test_selection(self):
        items = [release("v9.0.0", prefix="other-egg-"), release("v0.6.0-rc.1", pre=True), release("v0.5.2", assets=()),
                 release("v0.5.3", draft=True), release("v0.5.1"), release("v0.4.0"), {"tag_name": None}, "junk"]
        self.assertEqual(newest_release(items, "0.5.0"), "v0.5.1")
        self.assertEqual(newest_release(items, "0.5.0-rc.2"), "v0.6.0-rc.1")
        self.assertIsNone(newest_release(items, "0.5.1"))
        self.assertEqual(newest_release([release("v0.5.0")], "0.5.0-rc.9"), "v0.5.0")
        self.assertIsNone(newest_release([release("v0.6.0", pre=True)], "0.5.0"))  # marked as pre-release on GitHub

    def test_reports_each_version_once(self):
        checker = self.checker([release("v0.5.1")])
        checker.check()
        checker.check()
        self.assertEqual(self.events, [("update_available", {"version": "v0.5.1"})])
        self.assertEqual(self.ctl.update_available, "v0.5.1")
        lines = len(self.said)
        checker.check(manual=True)
        self.assertGreater(len(self.said), lines)
        self.assertEqual(len(self.events), 1)
        request = checker.opener.requests[0]
        self.assertTrue(request.full_url.startswith("https://api.github.com/repos/CoyWorks/"))
        self.assertIsNone(request.get_header("Authorization"))

    def test_failures_are_quiet_and_keep_last_result(self):
        self.ctl.update_available = "v0.5.1"
        for data in (OSError("x"), b"not json", {"message": "rate limited"}):
            self.said.clear()
            checker = self.checker(data)
            checker.check()
            checker.check()
            self.assertEqual(len(self.said), 1)
            checker.check(manual=True)
            self.assertEqual(len(self.said), 2)
        self.assertEqual(self.ctl.update_available, "v0.5.1")
        self.assertEqual(self.events, [])

    def test_disabled_check_makes_no_request_and_close_is_immediate(self):
        self.ctl.config = {"update_check": False}
        checker = self.checker([release("v0.5.1")])
        with patch.object(ark_updates, "FIRST_CHECK_SECONDS", 0), patch.object(ark_updates, "INTERVAL_SECONDS", .01):
            checker.start()
            time.sleep(.1)
            self.assertEqual(checker.opener.requests, [])
            self.ctl.config = {}
            time.sleep(.1)
            self.assertTrue(checker.opener.requests)
            checker.close()
            checker.thread.join(1)
        self.assertFalse(checker.thread.is_alive())
        with self.assertRaises(ValueError):
            ark_updates.update_check_enabled({"update_check": "yes"})


if __name__ == "__main__":
    unittest.main()
