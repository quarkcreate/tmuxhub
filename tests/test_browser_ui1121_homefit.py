"""首页布局真 Chrome 验收：大总管开着时确认框/原始屏幕打开，首页发送框始终在屏幕内。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1121HomeFitTest(unittest.TestCase):
    def test_ui1121_homefit_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1121_homefit.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("6/6 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
