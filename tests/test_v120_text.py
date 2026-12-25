"""按系统换说法：状态接口平台名；Linux 文案/提示/隐藏 iTerm；Mac 原话不变。"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import util


class PlatTextBase(unittest.TestCase):
    def setUp(self):
        self.old_env = dict(os.environ)
        self.addCleanup(self._restore_env)
        self.tmp = Path(tempfile.mkdtemp(prefix="text256-", dir=str(util.TMPBASE)))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "root"
        self.root.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        os.environ.update({"HOME": str(self.home), "AGENTHUB_ROOT": str(self.root),
                           "HUB_HOME": "", "HUB_PROJECT": "p1", "HUB_SESSION": "hub-p1",
                           "HUB_BACKUP_DIR": str(self.tmp / "backup"),
                           "HUB_TMP_DIR": str(self.tmp / "tmp"),
                           "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0",
                           "HUB_WATCHDOG": "0", "HUB_DELIVERD_AUTO": "0"})
        (self.tmp / "backup").mkdir()
        (self.tmp / "tmp").mkdir()
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.ui.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.ui.pane_pids = lambda: {}

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def platform(self, name):
        self.addCleanup(setattr, sys, "platform", sys.platform)
        sys.platform = name

    def fake_open(self, rc=0):
        log = self.tmp / "open.log"
        p = self.bin / "fake-open"
        p.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$HUB_OPEN_LOG\"\nexit " + str(rc) + "\n")
        p.chmod(0o755)
        os.environ["HUB_OPEN_CMD"] = str(p)
        os.environ["HUB_OPEN_LOG"] = str(log)
        # Mac 打开文件夹直接用 open，不看 HUB_OPEN_CMD：也换成假的，测试绝不真的打开访达
        shutil.copy(p, self.bin / "open")
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        return log


class PlatformPayloadTest(PlatTextBase):
    def test_platform_kind_only_uses_hubplat(self):
        plat = util.load_module(util.ROOT / "hubplat.py", dict(os.environ))
        self.platform("darwin")
        self.assertEqual(plat.platform_kind(), "mac")
        self.platform("linux")
        self.assertEqual(plat.platform_kind(), "linux")

    def test_state_and_projects_payload_carry_platform_and_tmux_session(self):
        self.platform("darwin")
        self.assertEqual(self.ui.state()["platform"], "mac")
        self.assertEqual(self.ui.state()["tmux_session"], "hub-p1")
        self.assertEqual(self.ui.projects_payload()["platform"], "mac")
        self.platform("linux")
        self.assertEqual(self.ui.state()["platform"], "linux")
        self.assertEqual(self.ui.projects_payload()["platform"], "linux")
        self.assertEqual(self.ui.sidebar_payload()["platform"], "linux")


class UIPlatformTextTest(PlatTextBase):
    def test_reveal_path_wording_mac_and_linux(self):
        self.fake_open()
        work = self.home / "work"
        work.mkdir()
        pdir = self.root / "projects" / "p1"
        pdir.mkdir(parents=True)
        (pdir / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(work)}}}))
        f = work / "a.txt"
        f.write_text("x")
        secret = work / ".env"
        secret.write_text("K=v")
        self.platform("darwin")
        self.assertEqual(self.ui.reveal_path(str(f), "w"), "已在访达显示")
        self.assertEqual(self.ui.reveal_path(str(secret), "w"), "这个路径不允许在访达中显示")
        self.platform("linux")
        self.assertEqual(self.ui.reveal_path(str(f), "w"), "已在文件管理器显示")
        denied = self.ui.reveal_path(str(secret), "w")
        self.assertIn("文件管理器", denied)
        self.assertNotIn("访达", denied)

    def test_open_workdir_wording_mac_and_linux(self):
        work = self.home / "project dir"
        work.mkdir()
        log = self.fake_open()
        (self.root / "projects.json").write_text(json.dumps(
            {"projects": {"p1": {"name": "p1", "workdir": str(work), "status": "active",
                                 "dir": str(self.root / "projects" / "p1")}}}))
        self.platform("darwin")
        self.assertIn("已在 Finder 打开", self.ui.action({"act": "open_workdir", "name": "p1"}))
        self.assertEqual(log.read_text().splitlines(), [f"-- {work}"])
        self.fake_open(rc=1)
        self.assertIn("打不开文件夹", self.ui.action({"act": "open_workdir", "name": "p1"}))
        self.fake_open()
        self.platform("linux")
        msg = self.ui.action({"act": "open_workdir", "name": "p1"})
        self.assertIn("已在文件管理器打开", msg)
        self.assertNotIn("Finder", msg)

    def test_no_iterm_hint_on_linux(self):
        self.platform("linux")
        self.ui.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")
        self.ui.pane_pids = lambda: {"w": 1}
        ih = self.ui.iterm_hint_info(True)
        self.assertFalse(ih["available"])
        self.assertTrue(ih["session"])
        self.assertFalse(ih["show"])
        st = self.ui.state()
        self.assertEqual(st["platform"], "linux")
        self.assertEqual(st["tmux_session"], "hub-p1")
        self.assertFalse(st["iterm_hint"]["show"])

    def test_iterm_action_on_linux_returns_tmux_attach_hint_without_hub(self):
        self.platform("linux")
        called = []
        self.ui.sh = lambda *a, **k: called.append(a) or "should-not-run"
        self.ui._session = lambda: "hub-p1"
        msg = self.ui.action({"act": "iterm"})
        self.assertEqual(msg, "tmux attach -t hub-p1")
        self.assertEqual(called, [])


class HubPlatformTextTest(PlatTextBase):
    def _hub(self):
        return util.load_module(util.ROOT / "hub", dict(os.environ))

    def test_attach_tabs_hint_and_cmd_attach_linux(self):
        h = self._hub()
        self.platform("linux")
        h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            h.cmd_attach(["--tabs"])
        self.assertEqual(out.getvalue().strip(), "tmux attach -t hub-p1")
        self.assertFalse((h.HOME / ".attach-tabs.command").exists())
        self.platform("darwin")
        self.assertEqual(h.attach_tabs_hint(),
                         "hub attach --tabs 在 iTerm2 里按标签页查看；或 hub attach（Ctrl-b w 切换窗口）")

    def test_keychain_wording_mac_and_linux(self):
        h = self._hub()
        old_keychain = h.keychain_set
        h.keychain_set = lambda pid, key: (True, "")
        self.addCleanup(setattr, h, "keychain_set", old_keychain)
        self.platform("darwin")
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO("sk-x\n")), contextlib.redirect_stdout(out):
            h.cmd_provider(["set-key", "deepseek", "--stdin"])
        self.assertIn("钥匙串", out.getvalue())
        self.platform("linux")
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO("sk-x\n")), contextlib.redirect_stdout(out):
            h.cmd_provider(["set-key", "deepseek", "--stdin"])
        self.assertIn("系统密钥库", out.getvalue())
        self.assertNotIn("钥匙串", out.getvalue())
        # 凭据拒绝原因也按平台换
        self.platform("linux")
        r = h.approve_suggestion("w", text="security find-generic-password -s agenthub -a deepseek -w")
        self.assertIn("系统密钥库", r["reason"])
        self.assertNotIn("钥匙串", r["reason"])


class BootstrapPlatformTextTest(unittest.TestCase):
    def _run_boot(self, is_mac):
        tmp = Path(tempfile.mkdtemp(prefix="boot256-", dir=str(util.TMPBASE)))
        self.addCleanup(util.safe_rmtree, tmp)
        home = tmp / "home"
        home.mkdir()
        root = tmp / "root"
        src = tmp / "src"
        src.mkdir()
        (src / "bootstrap.sh").write_text((util.ROOT / "bootstrap.sh").read_text())
        (src / "install.sh").write_text(
            "#!/bin/sh\nmkdir -p \"$AGENTHUB_ROOT\"\nprintf '8765\\n' > \"$AGENTHUB_ROOT/.ui_port\"\n")
        binp = tmp / "bin"
        binp.mkdir()
        for name, body in (("brew", "#!/bin/sh\nexit 0\n"), ("tmux", "#!/bin/sh\nexit 0\n"),
                           ("git", "#!/bin/sh\nexit 0\n"),
                           ("uname", "#!/bin/sh\necho %s\n" % ("Darwin" if is_mac else "Linux"))):
            p = binp / name
            p.write_text(body)
            p.chmod(0o755)
        env = dict(os.environ)
        env.update({"HOME": str(home), "AGENTHUB_ROOT": str(root), "TMPDIR": str(tmp),
                    "AGENTHUB_ITERM_APP": str(tmp / "no-iTerm.app"),
                    "PATH": str(binp) + os.pathsep + os.environ.get("PATH", "")})
        for k in ("HUB_PROJECT", "HUB_AGENT", "HUB_HOME", "HUB_SESSION"):
            env.pop(k, None)
        return subprocess.run(["sh", str(src / "bootstrap.sh"), "--yes", "--no-iterm"],
                              input="", text=True, capture_output=True, env=env, cwd=str(src), timeout=60)

    def test_bootstrap_wording_mac_and_linux(self):
        r_mac = self._run_boot(True)
        self.assertEqual(r_mac.returncode, 0, r_mac.stdout + r_mac.stderr)
        self.assertIn("Key 只存 macOS 钥匙串", r_mac.stdout)
        self.assertNotIn("系统密钥库", r_mac.stdout)
        r_linux = self._run_boot(False)
        self.assertEqual(r_linux.returncode, 0, r_linux.stdout + r_linux.stderr)
        self.assertIn("Key 只存系统密钥库", r_linux.stdout)
        self.assertIn("tmux attach -t 会话名", r_linux.stdout)
        self.assertNotIn("macOS 钥匙串", r_linux.stdout)
        self.assertNotIn("iTerm", r_linux.stdout)


if __name__ == "__main__":
    unittest.main()
