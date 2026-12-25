"""codex/agy 确认框看原始屏幕后手动允许真 Chrome 验收（假 API，不启动真 codex/agy；1280/900 宽和 640 高截图）。"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI1121RawAskTest(unittest.TestCase):
    def test_ui1121_rawask_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui1121_rawask.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("16/16 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
