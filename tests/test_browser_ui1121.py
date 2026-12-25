"""1.1.21 界面小毛病真浏览器验收。

tests/browser/accept_ui1121.js 用本地假 API（按后端真实返回格式）加载 ui.html 验 9 条：
设置/新建项目加载态与重试、新建项目更多选项、900 宽原始屏幕标签、空项目侧栏新会话按钮、
首页大总管加载态与启动按钮、启动过再停用的空态、矮屏确认框+排队布局、看全后换框失效、向导 3 秒后退出。
不碰 tmux/正在使用的面板/真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1121Test(unittest.TestCase):
    def test_ui1121_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1121.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("16/16 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
