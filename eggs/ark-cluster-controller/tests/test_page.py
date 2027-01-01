import pathlib
import re
import shutil
import subprocess
import unittest

WEB = pathlib.Path(__file__).resolve().parents[1] / "app/web"


class PageTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_script_can_be_loaded(self):
        """One double name makes the whole dashboard stay empty."""
        result = subprocess.run(["node", "--check", str(WEB / "app.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_script_only_uses_elements_that_exist(self):
        page, script = (WEB / "index.html").read_text(), (WEB / "app.js").read_text()
        ids = re.findall(r'id="([^"]+)"', page)
        self.assertEqual(sorted(ids), sorted(set(ids)))
        self.assertEqual(set(re.findall(r'\$\("([^"]+)"\)', script)) - set(ids), set())


if __name__ == "__main__":
    unittest.main()
