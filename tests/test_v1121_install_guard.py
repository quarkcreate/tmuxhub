"""装测试环境时不能停掉正在用的面板：launchd 按服务名认服务，和 HOME、安装目录无关。

安全：假 launchctl 放在 PATH 最前面，真的那个一次都不会被调用。"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import util


@unittest.skipUnless(util.IS_DARWIN, "launchd 后台服务防抢仅 macOS")
class InstallGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.TMPBASE, prefix="guard-"))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.la = self.tmp / "la"
        self.la.mkdir()
        self.calls = self.tmp / "launchctl.log"
        fake = self.tmp / "fakebin"
        fake.mkdir()
        for name in ("launchctl", "open"):
            f = fake / name
            f.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.calls}"\n')
            f.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if k not in ("HUB_HOME", "HUB_PROJECT", "AGENTHUB_ROOT")}
        self.env.update(HOME=str(self.home), PATH=f"{fake}{os.pathsep}{os.environ['PATH']}",
                        HUB_BACKUP_DIR=str(self.tmp / "backup"), HUB_TMP_DIR=str(self.tmp / "t"))

    def install(self, root, *extra):
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", str(root),
                            "--bin-dir", str(self.tmp / "bin"), "--launchd-dir", str(self.la), *extra],
                           env=self.env, capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def called(self):
        return self.calls.read_text() if self.calls.exists() else ""

    def test_changed_home_never_calls_launchctl(self):
        """故意不带 --no-register：只改 HOME 也不能碰系统服务。"""
        out = self.install(self.home / "tmuxhub")
        self.assertIn("没有注册后台服务", out)
        self.assertEqual(self.called(), "")

    def test_service_of_another_install_is_left_alone(self):
        first = self.tmp / "first"
        self.install(first, "--no-register", "--skip-open")
        before = {p.name: p.read_bytes() for p in self.la.glob("*.plist")}
        self.assertEqual(len(before), 3)
        out = self.install(self.tmp / "second")
        self.assertIn("已经属于另一份安装", out)
        self.assertEqual({p.name: p.read_bytes() for p in self.la.glob("*.plist")}, before)
        self.assertEqual(self.called(), "")
        out = self.install(first, "--no-register", "--skip-open")  # 同一份安装重跑照常更新
        self.assertNotIn("已经属于另一份安装", out)



class ForeignTmuxTest(unittest.TestCase):
    """隔离环境忘了设 HUB_TMUX_SOCKET 时，直接拒绝，不去动默认 tmux 里正在用的会话。"""

    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_root(HUB_TMUX_SOCKET=None)
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.old)))
        account = self.tmp / "account"  # 当作账号的主目录，里面有一份正在用的安装
        (account / "tmuxhub").mkdir(parents=True)
        (account / "tmuxhub" / "projects.json").write_text("{}")
        self.account = account
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, str(v))
        self.hub = util.load_module(util.ROOT / "hub", env)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ran = []
        for m in (self.hub, self.ui):
            m.hubconfig._account_home = lambda: str(self.account)
            m.subprocess = type("S", (), {
                "run": staticmethod(lambda *a, **k: self.ran.append(a) or subprocess.CompletedProcess(a, 0, "", "")),
                "CompletedProcess": subprocess.CompletedProcess})

    def test_isolated_root_cannot_touch_the_default_tmux(self):
        for args in (("kill-window", "-t", "hub-main:w"), ("detach-client", "-s", "hub-main"),
                     ("send-keys", "-t", "hub-main:w", "Enter"), ("has-session", "-t", "hub-main")):
            with self.assertRaises(SystemExit) as c:
                self.hub.tmux(*args)
            self.assertIn("已拒绝", str(c.exception))
            r = self.ui.tmux(*args)
            self.assertEqual(r.returncode, 1)
            self.assertIn("已拒绝", r.stderr)
        self.assertEqual(self.ran, [])

    def test_own_socket_and_real_install_still_work(self):
        self.hub.TMUX, self.ui.TMUX = ["tmux", "-L", "mine"], ["tmux", "-L", "mine"]
        self.hub.tmux("list-sessions")
        self.ui.tmux("list-sessions")
        self.assertEqual(len(self.ran), 2)
        self.hub.TMUX = ["tmux"]
        self.hub.hubconfig.ROOT = self.account / "tmuxhub"  # 正在用的那份自己
        self.hub.tmux("list-sessions")
        self.assertEqual(len(self.ran), 3)

    def test_custom_root_works_when_there_is_no_default_install(self):
        (self.account / "tmuxhub" / "projects.json").unlink()  # 只装在别处的用户不受影响
        self.hub.tmux("list-sessions")
        self.assertEqual(len(self.ran), 1)

    def test_tests_themselves_use_a_private_default_socket(self):
        self.assertTrue(self.old["TMUX_TMPDIR"].startswith(str(util.SAFE_BASE)))
        self.assertNotIn("TMUX", self.old)


if __name__ == "__main__":
    unittest.main()
