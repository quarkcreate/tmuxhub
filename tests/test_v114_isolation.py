"""1.1.4 隔离安全：默认备份/临时目录跟随 AGENTHUB_ROOT，不继承真实外接盘。"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import tmpbase
import util


class DefaultsIsolationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.TMPBASE, prefix="v114-"))
        self.saved = {k: os.environ.get(k) for k in
                      ("HOME", "AGENTHUB_ROOT", "HUB_HOME", "HUB_BACKUP_DIR", "HUB_TMP_DIR")}
        for k in ("HUB_HOME", "HUB_BACKUP_DIR", "HUB_TMP_DIR"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        util.safe_rmtree(self.tmp)

    def _load(self, root, home=None):
        os.environ["AGENTHUB_ROOT"] = str(root)
        os.environ["HOME"] = str(home or (self.tmp / "home"))
        return util.load_module(util.ROOT / "hubconfig.py")

    def test_custom_root_defaults_inside_root(self):
        root = self.tmp / "iso"
        cfg = self._load(root)
        d = cfg.defaults()
        self.assertEqual(d["tmp_dir"], str(root / "tmp"))
        self.assertEqual(d["backup_dir"], str(root / "backup"))

    def test_env_overrides_custom_root(self):
        root = self.tmp / "iso"
        os.environ["HUB_BACKUP_DIR"] = str(self.tmp / "b")
        os.environ["HUB_TMP_DIR"] = str(self.tmp / "t")
        cfg = self._load(root)
        d = cfg.defaults()
        self.assertEqual(d["backup_dir"], str(self.tmp / "b"))
        self.assertEqual(d["tmp_dir"], str(self.tmp / "t"))

    def test_changed_home_stays_inside_install(self):
        """只改 HOME 就装一份（当时没设 HUB_BACKUP_DIR）：默认目录要留在那份安装里。"""
        home = self.tmp / "home"
        root = home / "tmuxhub"
        d = self._load(root, home).defaults()
        self.assertEqual(d["backup_dir"], str(root / "backup"))
        self.assertEqual(d["tmp_dir"], str(root / "tmp"))

    def test_hub_home_elsewhere_stays_inside(self):
        home = self.tmp / "home"
        cfg = self._load(home / "tmuxhub", home)
        cfg._account_home = lambda: str(home)
        os.environ["HUB_HOME"] = str(self.tmp / "other")
        d = cfg.defaults()
        self.assertEqual(d["backup_dir"], str(self.tmp / "other" / "backup"))
        self.assertEqual(d["tmp_dir"], str(self.tmp / "other" / "tmp"))

    def test_real_process_with_changed_home_stays_inside(self):
        """真起一个进程，不替换任何函数：不能指到真实备份目录。"""
        home = self.tmp / "home"
        home.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k not in ("AGENTHUB_ROOT", "HUB_HOME", "HUB_PROJECT", "HUB_BACKUP_DIR", "HUB_TMP_DIR")}
        env["HOME"] = str(home)
        r = subprocess.run([sys.executable, "-c", "import hubconfig, json; print(json.dumps(hubconfig.defaults()))"],
                           cwd=str(util.ROOT), env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        real_backup = str(tmpbase.real_backup() or "/nonexistent-real-backup")
        for k in ("backup_dir", "tmp_dir"):
            self.assertFalse(d[k].startswith(real_backup), d[k])
        if d["backup_dir"]:
            self.assertEqual(d["backup_dir"], str((home / "tmuxhub" / "backup").resolve()))

    def test_install_root_defaults_to_system_tmp_and_no_backup(self):
        home = self.tmp / "home"
        root = home / "tmuxhub"
        cfg = self._load(root, home)
        cfg._account_home = lambda: str(home)  # 当作账号真实的主目录
        os.environ["HUB_HOME"] = str(root / "projects" / "demo")  # 会话里的正常用法
        d = cfg.defaults()
        self.assertEqual(d["backup_dir"], "")
        self.assertEqual(d["tmp_dir"], tempfile.gettempdir())

    def test_explicit_config_values_still_win(self):
        root = self.tmp / "iso"
        cfg = self._load(root)
        cfg.save({**cfg.defaults(), "backup_dir": str(self.tmp / "explicit-b"),
                  "tmp_dir": str(self.tmp / "explicit-t")})
        d = cfg.load()
        self.assertEqual(d["backup_dir"], str(self.tmp / "explicit-b"))
        self.assertEqual(d["tmp_dir"], str(self.tmp / "explicit-t"))

    @unittest.skipUnless(util.IS_DARWIN, "launchd 模板仅 macOS")
    def test_launchd_autoup_guard_is_wired(self):
        tpl = (util.ROOT / "templates" / "local.tmuxhub.plist.template").read_text()
        ins = (util.ROOT / "install.sh").read_text()
        self.assertIn("HUB_NO_AUTOUP", tpl)
        self.assertIn("__NO_AUTOUP__", ins)
        self.assertIn('elif [ "$FORMAL" = 0 ]; then', ins)

    @unittest.skipUnless(shutil.which("tmux"), "需要 tmux")
    def test_isolated_root_does_not_auto_start_deliverd_or_boss(self):
        root, env = util.isolated_root(HUB_DELIVERD_AUTO="1", HUB_WATCHDOG="1")
        self.addCleanup(util.safe_rmtree, root)
        self.addCleanup(lambda: subprocess.run(["tmux", "-L", env["HUB_TMUX_SOCKET"], "kill-server"],
                                               capture_output=True))
        env["AGENTHUB_ROOT"] = str(root)
        env["HUB_HOME"] = None
        env["HUB_TMUX_SOCKET"] = "v114-" + str(os.getpid())
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        bindir = root / "bin"
        bindir.mkdir()
        log = root / "fake-claude.log"
        claude = bindir / "claude"
        claude.write_text("#!/bin/sh\nprintf 'claude %s\\n' \"$*\" >> \"$HUB_FAKE_CLAUDE_LOG\"\nsleep 1\n")
        claude.chmod(0o755)
        os.environ["PATH"] = str(bindir) + os.pathsep + os.environ.get("PATH", "")
        os.environ["HUB_FAKE_CLAUDE_LOG"] = str(log)
        h = util.load_module(util.ROOT / "hub", env)
        h.ensure_hq()
        # 先放一个空的项目 tmux 会话（模拟面板/用户之前开过会话）；旧链路会在
        # deliver -> ensure_deliverd -> watchdog 中拉起 boss，这里必须不再发生
        subprocess.run(["tmux", "-L", env["HUB_TMUX_SOCKET"], "new-session", "-d",
                        "-s", h.SESSION, "-n", "empty"], check=True)
        # 任务 add 会给 boss 发通知；不能因此自动起投递器/看门狗/boss
        h.cmd_task(["add", "隔离测试", "--to", "boss"])
        h.cmd_send(["boss", "隔离消息"])
        self.assertEqual(log.read_text() if log.exists() else "", "")
        out = subprocess.run(["tmux", "-L", env["HUB_TMUX_SOCKET"], "list-windows", "-a"],
                             capture_output=True, text=True)
        self.assertIn("empty", out.stdout)
        self.assertNotIn("_deliverd", out.stdout)
        self.assertNotIn(":boss", out.stdout)
        # hub ui 启动本身也不能拉起会话
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        ui_env = dict(os.environ, HUB_UI_PORT=str(port), HUB_HOME="")
        ui_env.pop("HUB_HOME", None)
        proc = subprocess.Popen([sys.executable, str(util.ROOT / "ui.py")], env=ui_env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(1.0)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.assertEqual(log.read_text() if log.exists() else "", "")
        out = subprocess.run(["tmux", "-L", env["HUB_TMUX_SOCKET"], "list-windows", "-a"],
                             capture_output=True, text=True)
        self.assertNotIn("_deliverd", out.stdout)
        self.assertNotIn(":boss", out.stdout)
        # 自定义根的 watchdog 默认关闭恢复；安装根仍为 true
        cfg = h.hubconfig
        self.assertFalse(cfg.load().get("watchdog_recover_boss"))

    def test_install_root_auto_start_flag_unchanged(self):
        home = self.tmp / "home"
        root = home / "tmuxhub"
        cfg = self._load(root, home)
        self.assertTrue(cfg.defaults().get("watchdog_recover_boss"))


if __name__ == "__main__":
    unittest.main()
