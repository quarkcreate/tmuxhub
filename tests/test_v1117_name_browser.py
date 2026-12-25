"""1.1.17 新建会话中文名：无头 Chrome 真浏览器回归（隔离假 API，不启动真实 CLI）。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class NameDialogBrowserTest(unittest.TestCase):
    def test_chinese_name_create_and_red_errors(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_name.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("18/18 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
