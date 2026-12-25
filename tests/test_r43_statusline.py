import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import util


class Statusline43Test(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="slhome-"))
        self.proj = Path(tempfile.mkdtemp(prefix="slproj-"))
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".claude" / "statusline.py").write_text(
            "import sys; sys.stdin.read(); print('USER_STATUSLINE_OK')\n")
        (self.home / ".claude" / "settings.json").write_text(json.dumps(
            {"statusLine": {"type": "command", "command": "python3 ~/.claude/statusline.py"}}))
        self.env = {**os.environ, "HOME": str(self.home), "HUB_HOME": str(self.proj),
                    "HUB_AGENT": "a"}

    def tearDown(self):
        util.safe_rmtree(self.home)
        util.safe_rmtree(self.proj)

    def run_sl(self, raw, extra=None):
        return subprocess.run([sys.executable, str(util.ROOT / "statusline.py")],
                              input=raw, capture_output=True, text=True,
                              env={**self.env, **(extra or {})})

    def test_user_script_named_statusline_py_still_runs(self):
        r = self.run_sl(json.dumps({"model": {"display_name": "Opus"}}))
        self.assertEqual(r.stdout.strip(), "USER_STATUSLINE_OK")

    def test_invalid_json_does_not_overwrite_valid_state(self):
        good = json.dumps({"model": {"display_name": "Opus"}})
        self.run_sl(good)
        p = self.proj / "state" / "a.status.json"
        before = p.read_text()
        self.run_sl("not json")
        self.run_sl("[1, 2, 3]")
        self.assertEqual(p.read_text(), before)
        self.assertEqual(json.loads(p.read_text())["model"]["display_name"], "Opus")

    def test_recursion_marker_stops_wrapper(self):
        r = self.run_sl(json.dumps({"model": {"display_name": "X"}}),
                        {"AGENTHUB_IN_STATUSLINE": "1"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")
        self.assertFalse((self.proj / "state" / "a.status.json").exists())


if __name__ == "__main__":
    unittest.main()
