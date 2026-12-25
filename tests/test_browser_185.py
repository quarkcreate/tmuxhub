"""1.1.18 候选版修复验收（真浏览器 + 后端真实返回格式）。

tests/browser/accept_185.js 验：侧栏项目名不被额度标签挤没、按键条按确认框记忆、
向导走 project_new 后重名/部分建成/没启动如实说且只重试启动（接口变化后替换旧 setup 检查）、
快速接入保存/测试 Key 失败停下并脱敏且不清空、新建会话不再就地填 Key。
"""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from util import ROOT, chrome_path

CHROME = chrome_path()


class Browser185Test(unittest.TestCase):
    def test_v1118_fix_185(self):
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not CHROME.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(CHROME))
        r = subprocess.run(["node", str(ROOT / "tests" / "browser" / "accept_185.js")],
                           cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("10/10 项通过", r.stdout)


if __name__ == "__main__":
    unittest.main()
