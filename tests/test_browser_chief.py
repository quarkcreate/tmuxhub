"""可暂停大总管界面（第一批：首页与设置）真浏览器验收。

tests/browser/accept_chief.js 用本地假 API 加载 ui.html 验暂停/开启、发给项目总管、
给你的消息与未读数、发送失败保留文字、设置里开关等。不碰 tmux/正在使用的面板/真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserChiefTest(unittest.TestCase):
    def test_chief_pause_ui_first_batch(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_chief.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("12/12 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
