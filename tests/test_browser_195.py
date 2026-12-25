"""1.1.19 三个小毛病验收（真浏览器 + 后端真实返回格式）。

tests/browser/accept_195.js 验：侧栏长项目名+单会话额度标签（浅/深色/900px/窄侧栏）、
界面提示与报错的面板层文案转换、未启动/运行中空内容会话的对话区显示与启动失败原处原因。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class Browser195Test(unittest.TestCase):
    def test_v1119_small_195(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_195.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=40)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("8/8 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
