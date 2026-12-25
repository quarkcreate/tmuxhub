"""1.1.18 界面验收（无头 Chrome + CDP，独立于 accept_switch.js）。

tests/browser/accept_ui1118.js 用小型本地假 API 加载 ui.html，验第一批
（顶栏/更多/横条/圆点/窄屏/token）与第二批（弹窗折叠、按键条、状态条、原始屏幕小字）。
不碰 tmux、正在使用的面板和真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1118Test(unittest.TestCase):
    def test_ui1118_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1118.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("24/24 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
