"""1.2.2 问卷框真 Chrome 验收：首页只一处、提示句+6 按键、普通确认框照常允许；360 宽浅/深截图。"""
import os
import shutil
import subprocess
import unittest

from util import ROOT, chrome_path

CHROME = chrome_path()


class BrowserUI122QuestionTest(unittest.TestCase):
    def test_question_browser_checks(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_ui122_question.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
