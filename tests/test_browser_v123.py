"""1.2.3 设置页浏览器选择真 Chrome 验收：360 宽浅色/深色、点击保存、已卸载浏览器说明；假 API。"""
import os
import shutil
import subprocess
import unittest

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserV123SettingTest(unittest.TestCase):
    def test_browser_setting_page_real_chrome(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_browser_setting.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("6/6 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
