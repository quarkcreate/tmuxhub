"""（拆分后半）：真实浏览器验收（无头 Chrome + CDP）。

tests/browser/accept_switch2.js 验界面清爽度/对话视图滚动/等确认键盘转发/
1.1.17 修复/用户反馈样式/模型下拉/新任务弹窗等；与 accept_switch.js 各自独立。
没有 Chrome 或 node 的环境跳过；不碰 tmux、正在使用的面板和真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserSwitch2Test(unittest.TestCase):
    def test_switch_features_second_half(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_switch2.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("57/57 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
