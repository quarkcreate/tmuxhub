"""1.1.20 界面修复真浏览器验收。

tests/browser/accept_ui1120.js 用本地假 API（按后端真实返回格式）加载 ui.html 验：
确认框看全/允许带完整 seen、长确认框限高不挤屏幕、回到底部按钮不盖发送按钮、
认不出选项的确认框进待确认并可点进会话、向导启动即退出如实说、停用且没聊过的会话提示+启动。
不碰 tmux/正在使用的面板/真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1120Test(unittest.TestCase):
    def test_ui1120_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1120.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("13/13 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
