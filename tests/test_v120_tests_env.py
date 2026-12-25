"""测试环境：临时根来源、safe_rmtree 保护、Chrome 查找。"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tmpbase
import util


class TestBaseSelectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="env252-", dir=str(util.TMPBASE)))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.old_base = os.environ.get("HUB_TEST_BASE")
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        if self.old_base is None:
            os.environ.pop("HUB_TEST_BASE", None)
        else:
            os.environ["HUB_TEST_BASE"] = self.old_base

    def test_which_base(self):
        chosen, other = (self.tmp / n for n in ("chosen", "other"))
        for d in (chosen, other):
            d.mkdir()
        pick = lambda env, mac: tmpbase.choose(env, mac, other)
        self.assertEqual(pick(str(chosen), True), chosen.resolve())
        self.assertEqual(pick("", False), other.resolve())
        with self.assertRaises(SystemExit):  # Mac 上没指定：直接说，不悄悄选一个
            pick("", True)

    def test_dangerous_base_refused_everywhere(self):
        home = Path.home()
        backup = self.tmp / "data" / "backup"
        backup.mkdir(parents=True)
        patcher = mock.patch.dict(os.environ, {"HUB_REAL_BACKUP_DIR": str(backup)})
        patcher.start()
        self.addCleanup(patcher.stop)
        bad = ["/", "//", "/tmp", str(home), str(home.parent), str(home / "agenthub"), str(home / "tmuxhub"),
               str(backup.parent), str(backup), str(util.ROOT), str(util.ROOT / "tests")]
        for b in bad:
            with self.subTest(b), self.assertRaises(SystemExit):
                tmpbase.check(b)
        r = subprocess.run(["sh", str(util.ROOT / "run_tests.sh")], env=dict(os.environ, HUB_TEST_BASE="//"),
                           capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("不能用这个目录", r.stderr)

    def test_safe_rmtree_refuses_root_and_symlink_escape(self):
        with self.assertRaises(RuntimeError):
            util.safe_rmtree(util.SAFE_BASE)
        outside = Path("/etc")
        self.assertTrue(outside.exists())
        link = self.tmp / "link-out"
        link.symlink_to(outside)
        with self.assertRaises(RuntimeError):
            util.safe_rmtree(link)
        self.assertTrue(outside.exists())

    def test_chrome_env_priority_and_linux_default(self):
        fake = self.tmp / "fake-chrome"
        fake.write_text("#!/bin/sh\n")
        fake.chmod(0o755)
        with mock.patch.dict(os.environ, {"CHROME_BIN": str(fake)}):
            self.assertEqual(util.chrome_path(), fake)
        linuxbin = self.tmp / "linuxbin"
        linuxbin.mkdir()
        exe = linuxbin / "google-chrome"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        old_darwin = util.IS_DARWIN
        self.addCleanup(setattr, util, "IS_DARWIN", old_darwin)
        util.IS_DARWIN = False
        with mock.patch.dict(os.environ, {"PATH": str(linuxbin), "CHROME_BIN": ""}):
            self.assertEqual(util.chrome_path(), exe)

    @unittest.skipUnless(shutil.which("node"), "需要 node")
    def test_browser_helper_uses_same_sources(self):
        base = self.tmp / "browser-base"
        base.mkdir()
        chrome = self.tmp / "browser-chrome"
        chrome.write_text("#!/bin/sh\n")
        script = ("const e = require('./tests/browser/_test_env');"
                  "console.log(JSON.stringify([e.testBase(), e.chromePath()]));")
        env = dict(os.environ, HUB_TEST_BASE=str(base), CHROME_BIN=str(chrome))
        r = subprocess.run(["node", "-e", script], cwd=str(util.ROOT), env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [str(base.resolve()), str(chrome)])


if __name__ == "__main__":
    unittest.main()
