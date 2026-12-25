"""真 Chrome 验收 S1/S2：首页新建会话选项目；新建项目默认目录自动创建和自填目录白话提示。"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import util
from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1121FirstTest(unittest.TestCase):
    def test_ui1121_first_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        shots = Path(tempfile.mkdtemp(prefix="ui1121first-", dir=str(util.TMPBASE)))
        try:
            env = dict(os.environ, CHROME_BIN=str(CHROME), SHOT_DIR=str(shots))
            r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1121_first.js")],
                               cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("9/9 项通过", r.stdout)
        finally:
            util.safe_rmtree(shots)


if __name__ == "__main__":
    unittest.main()
