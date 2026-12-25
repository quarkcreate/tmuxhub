"""假平台真 Chrome 验收：Linux 换文案/隐藏 iTerm 改 tmux attach，Mac 不变；Mac/Linux 各截图。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI120PlatformTest(unittest.TestCase):
    def test_ui120_platform_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui120_platform.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("9/9 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
