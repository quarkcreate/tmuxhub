"""大总管界面第二批（新手向导/厂商引导/自动弹出条件/提示卡/统一去快速接入填 Key）真浏览器验收。

tests/browser/accept_wizard.js 用本地假 API（按后端真实返回格式）加载 ui.html，不碰 tmux/正在使用的面板/真实数据。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserWizardTest(unittest.TestCase):
    def test_chief_ui_second_batch(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_wizard.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("21/21 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
