"""1.1.22 界面四处小修真 Chrome 验收：重名提示/原始屏幕 reason/待确认滚动/新建项目启动团队提示。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1122SmallTest(unittest.TestCase):
    def test_ui1122_small_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1122_small.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("17/17 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
