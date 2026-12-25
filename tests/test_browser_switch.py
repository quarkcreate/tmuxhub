"""真实浏览器验收（无头 Chrome + CDP）。

tests/browser/accept_switch.js 用一个只提供 ui.html 的本地假 API 故意延迟旧会话
响应，再真实点击/导航，验证切换时先清屏、晚到的旧响应不覆盖新画面。
没有 Chrome 或 node 的环境跳过；不碰 tmux、正在使用的面板和真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserSwitchTest(unittest.TestCase):
    def test_switch_does_not_show_previous_screen(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_switch.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("62/62 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
