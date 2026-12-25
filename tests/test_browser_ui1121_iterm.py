"""项目页顶部 iTerm 窗口没打开提示真浏览器验收（假 API，不启动真 iTerm；1280/375 宽截图）。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path, IS_DARWIN

CHROME = chrome_path()


@unittest.skipUnless(IS_DARWIN, "iTerm 窗口提示仅 macOS")
class BrowserUI1121ItermTest(unittest.TestCase):
    def test_ui1121_iterm_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1121_iterm.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("11/11 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
