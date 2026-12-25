"""1.1.6 路径在访达显示：存在/不存在、敏感、软链、..、- 开头、无口令。"""
import json
import os
import stat
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

import util


SHOWN = "已在访达显示" if util.IS_DARWIN else "已在文件管理器显示"


def opened(p):
    """Mac 用 open -R 选中它；Linux 打开它所在的文件夹。"""
    p = p.resolve()
    return f"-R -- {p}" if util.IS_DARWIN else str(p if p.is_dir() else p.parent)


class RevealPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.home = self.tmp / "fakehome"
        self.work = self.home / "work"
        self.work.mkdir(parents=True)
        self.home.joinpath(".ssh").mkdir()
        self.home.joinpath("Library/Keychains").mkdir(parents=True)
        for k, v in env.items():
            os.environ[k] = str(v)
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.home)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp)
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(self.work)}}}))
        self.log = self.tmp / "open.log"
        self.fake_open = self.tmp / "fake-open"
        self.fake_open.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$HUB_OPEN_LOG\"\n")
        self.fake_open.chmod(self.fake_open.stat().st_mode | stat.S_IXUSR)
        os.environ["HUB_OPEN_CMD"] = str(self.fake_open)
        os.environ["HUB_OPEN_LOG"] = str(self.log)
        self.ui = util.load_module(util.ROOT / "ui.py", env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_existing_file_and_dir(self):
        f = self.work / "a.txt"; f.write_text("x")
        self.assertIn(SHOWN, self.ui.reveal_path(str(f), "w"))
        self.assertEqual(self.calls()[-1], opened(f))
        self.ui.reveal_path(str(self.work), "w")
        self.assertEqual(self.calls()[-1], opened(self.work))

    def test_missing_is_reported_without_open(self):
        self.assertEqual(self.ui.reveal_path(str(self.work / "nope"), "w"), "文件不存在或已移动")
        self.assertFalse(self.log.exists())

    def test_relative_path_uses_session_cwd(self):
        f = self.work / "rel.txt"; f.write_text("x")
        self.assertIn(SHOWN, self.ui.reveal_path("rel.txt", "w"))
        self.assertEqual(self.calls()[-1], opened(f))

    def test_sensitive_names_and_keychains_rejected(self):
        for p in (self.work / ".ui_token", self.home / ".ssh" / "id_rsa",
                  self.home / "Library" / "Keychains" / "login.keychain",
                  self.work / "credentials.json", self.work / "env-x.sh"):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
            self.assertNotIn(SHOWN, self.ui.reveal_path(str(p), "w"), p)
        self.assertFalse(self.log.exists())

    def test_symlink_to_sensitive_rejected(self):
        secret = self.home / ".ssh" / "id_rsa"; secret.write_text("x")
        link = self.work / "looks-safe.txt"; link.symlink_to(secret)
        self.assertNotIn(SHOWN, self.ui.reveal_path(str(link), "w"))
        self.assertFalse(self.log.exists())

    def test_dotdot_escape_to_system_rejected(self):
        self.assertNotIn(SHOWN, self.ui.reveal_path("../../etc/passwd", "w"))
        self.assertFalse(self.log.exists())

    def test_dash_filename_is_passed_after_double_dash(self):
        f = self.work / "-dash.txt"; f.write_text("x")
        self.assertIn(SHOWN, self.ui.reveal_path("-dash.txt", "w"))
        self.assertEqual(self.calls()[-1], opened(f))

    def test_post_without_token_is_403(self):
        self.ui.TOKEN = "test-token"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{srv.server_address[1]}/api/act",
                data=b"{}", method="POST", headers={"Origin": "http://127.0.0.1"})
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(e.exception.code, 403)
        finally:
            srv.shutdown(); srv.server_close(); th.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
