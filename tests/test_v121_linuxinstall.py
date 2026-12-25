"""1.2.1/1.2.2 Linux 安装和后台服务：systemd/nohup、linger、防抢、特殊字符、bootstrap、check_env。
全部用假 uname/systemctl/loginctl/nohup/包管理器 + 隔离 PATH/HOME，不执行真的命令，不写真实 HOME。"""
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import util

INSTALL = util.ROOT / "install.sh"
BOOT = util.ROOT / "bootstrap.sh"
HOST_PATH = os.pathsep.join(p for p in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin",
                                        "/usr/sbin", "/sbin") if os.path.isdir(p))
REAL_PY = sys.executable


def _putbin(bindir, name, body):
    p = bindir / name
    if p.is_symlink() or p.exists():
        p.unlink()
    p.write_text(body)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return p


class LinuxInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.SAFE_BASE, prefix="v121lin-"))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.backup = self.tmp / "backup"
        self.backup.mkdir()
        self.tmpdir = self.tmp / "tmp"
        self.tmpdir.mkdir()
        self.tools = self.tmp / "tools"
        self.tools.mkdir()
        self.systemctl_log = self.tmp / "systemctl.log"
        self.loginctl_log = self.tmp / "loginctl.log"
        self.nohup_log = self.tmp / "nohup.log"
        self.units = self.tmp / "units"
        self._make_tools()

    def _link_tools(self):
        for name in ("sh", "dirname", "mkdir", "cp", "chmod", "ln", "rm", "env", "sed", "awk",
                     "head", "tr", "ps", "sleep", "cat", "id", "grep"):
            src = shutil.which(name, path=HOST_PATH)
            if src:
                os.symlink(src, self.tools / name)

    def _put_systemctl(self):
        _putbin(self.tools, "systemctl", (
            "#!/bin/sh\n"
            "if [ -n \"${SYSTEMCTL_LOG:-}\" ]; then printf '%s\\n' \"$*\" >> \"$SYSTEMCTL_LOG\"; fi\n"
            "if [ -n \"${FAKE_SYSTEMCTL_ALL_FAIL:-}\" ]; then exit 1; fi\n"
            "if [ -n \"${FAKE_SYSTEMD_STOP_FAIL:-}\" ] && [ \"$1\" = \"--user\" ] && [ \"$2\" = \"stop\" ]; then exit 1; fi\n"
            "if [ -n \"${FAKE_SYSTEMD_DISABLE_FAIL:-}\" ] && [ \"$1\" = \"--user\" ] && [ \"$2\" = \"disable\" ]; then\n"
            "  case \" ${FAKE_SYSTEMD_DISABLE_FAIL} \" in *\" $3 \"*) exit 1;; esac\n"
            "fi\n"
            "if [ \"$1\" = \"--user\" ] && [ \"$2\" = \"is-active\" ]; then\n"
            "  if [ -n \"${FAKE_SYSTEMD_SLEEPY_SERVICE:-}\" ] && [ \"$3\" = \"$FAKE_SYSTEMD_SLEEPY_SERVICE\" ] && [ ! -e \"$FAKE_SYSTEMD_SLEEP_FILE\" ]; then\n"
            "    : > \"$FAKE_SYSTEMD_SLEEP_FILE\"; printf 'activating\\n'; exit 1\n"
            "  fi\n"
            "  if [ -n \"${FAKE_SYSTEMD_CRASHY:-}\" ] && [ \"$3\" = \"$FAKE_SYSTEMD_CRASHY\" ]; then\n"
            "    [ \"$(grep -c \"is-active $3\" \"$SYSTEMCTL_LOG\")\" -le 1 ] && { printf 'active\\n'; exit 0; }\n"
            "    printf 'activating\\n'; exit 3\n"
            "  fi\n"
            "  case \" ${FAKE_SYSTEMD_INACTIVE:-} \" in\n"
            "    *\" all \"*) printf 'inactive\\n'; exit 1;;\n"
            "    *\" $3 \"*) printf 'inactive\\n'; exit 1;;\n"
            "  esac\n"
            "  printf 'active\\n'; exit 0\n"
            "fi\n"
            "if [ -n \"${FAKE_SYSTEMD_BUS_FAIL:-}\" ] && [ \"$1\" = \"--user\" ] && [ \"$2\" = \"show-environment\" ]; then exit 1; fi\n"
            "if [ -n \"${FAKE_SYSTEMD_FAIL_CMD:-}\" ] && [ \"$*\" = \"$FAKE_SYSTEMD_FAIL_CMD\" ]; then exit 1; fi\n"
            "exit 0\n"))

    def _make_tools(self):
        self._link_tools()
        _putbin(self.tools, "uname", "#!/bin/sh\nprintf 'Linux\\n'\n")
        _putbin(self.tools, "tmux", "#!/bin/sh\ncase \"$1\" in -V|--version) printf 'tmux 3.4\\n';; esac\nexit 0\n")
        _putbin(self.tools, "python3", (
            "#!/bin/sh\n"
            "if [ \"$1\" = \"--version\" ]; then printf 'Python 3.10.12\\n'; exit 0; fi\n"
            "if [ \"$1\" = \"-c\" ]; then\n"
            "  case \"$2\" in\n"
            "    *pwd.getpwuid*) if [ -n \"${FAKE_REAL_HOME:-}\" ]; then printf '%s\\n' \"$FAKE_REAL_HOME\"; exit 0; fi;;\n"
            "  esac\n"
            "fi\n"
            f"exec {shlex.quote(REAL_PY)} \"$@\"\n"))
        _putbin(self.tools, "nohup", (
            "#!/bin/sh\n"
            "if [ -n \"${NOHUP_LOG:-}\" ]; then printf 'nohup %s\\n' \"$*\" >> \"$NOHUP_LOG\"; fi\n"
            "exit 0\n"))
        _putbin(self.tools, "loginctl", (
            "#!/bin/sh\n"
            "if [ -n \"${LOGINCTL_LOG:-}\" ]; then printf '%s\\n' \"$*\" >> \"$LOGINCTL_LOG\"; fi\n"
            "case \"$*\" in\n"
            "  *enable-linger*) echo ENABLE-LINGER-CALLED >> \"$LOGINCTL_LOG\"; exit 0;;\n"
            "  *show-user*) printf '%s\\n' \"${FAKE_LINGER:-yes}\"; exit 0;;\n"
            "esac\n"
            "exit 0\n"))
        self._put_systemctl()

    def env(self, extra=None, real_home=None):
        e = {k: v for k, v in os.environ.items()
             if k not in ("HUB_HOME", "HUB_PROJECT", "AGENTHUB_ROOT", "HUB_TMUX_SOCKET", "TMUX",
                          "SYSTEMCTL_LOG", "LOGINCTL_LOG", "NOHUP_LOG", "FAKE_LINGER",
                          "FAKE_SYSTEMD_BUS_FAIL", "FAKE_SYSTEMD_FAIL_CMD", "FAKE_SYSTEMCTL_ALL_FAIL",
                          "FAKE_SYSTEMD_DISABLE_FAIL", "FAKE_SYSTEMD_INACTIVE", "FAKE_SYSTEMD_CRASHY",
                          "FAKE_SYSTEMD_SLEEPY_SERVICE", "FAKE_SYSTEMD_SLEEP_FILE",
                          "FAKE_SYSTEMD_STOP_FAIL", "FAKE_PS_CMD", "FAKE_REAL_HOME")}
        e.update({
            "HOME": str(self.home), "HUB_BACKUP_DIR": str(self.backup),
            "HUB_TMP_DIR": str(self.tmpdir), "TMPDIR": str(self.tmpdir),
            "HUB_TMUX_SOCKET": "qa265-sock", "PATH": str(self.tools), "SHELL": "/bin/bash",
            "USER": "testuser", "LOGNAME": "testuser",
            "SYSTEMCTL_LOG": str(self.systemctl_log), "LOGINCTL_LOG": str(self.loginctl_log),
            "NOHUP_LOG": str(self.nohup_log), "FAKE_LINGER": "yes",
            "FAKE_REAL_HOME": os.path.realpath(real_home if real_home is not None else self.home),
            "AGENTHUB_ROOT": str(self.tmp / "root"),
        })
        if extra:
            e.update(extra)
        return e

    def install(self, root, *extra, env=None, timeout=90):
        return subprocess.run(
            ["/bin/sh", str(INSTALL), "--root", str(root), "--bin-dir", str(self.tmp / "binlink"),
             "--launchd-dir", str(self.units), *extra],
            env=env or self.env(), capture_output=True, text=True, timeout=timeout)

    def called(self):
        return self.systemctl_log.read_text() if self.systemctl_log.exists() else ""

    def log_called(self):
        return self.loginctl_log.read_text() if self.loginctl_log.exists() else ""

    def nohup_called(self):
        return self.nohup_log.read_text() if self.nohup_log.exists() else ""

    # ---- systemd unit ----
    def test_linux_systemd_three_units_environment_path_and_linger(self):
        root = self.tmp / "root"
        env = self.env(extra={"SHELL": "/bin/bash", "HUB_NO_AUTOUP": "0"})
        r = self.install(root, "--no-register", "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        units = sorted(p.name for p in self.units.glob("*.service"))
        self.assertEqual(units, ["tmuxhub-deliverd.service", "tmuxhub-ui.service", "tmuxhub.service"])
        service_path = f"{self.tmp / 'binlink'}:{self.home / '.local/bin'}:{self.tools}"
        for name in units:
            text = (self.units / name).read_text()
            self.assertIn("KillMode=process", text)
            self.assertIn("LANG=C.UTF-8", text)
            self.assertIn(f"AGENTHUB_ROOT={root}", text)
            self.assertIn(f"SHELL=/bin/bash", text)
            self.assertIn(f"PATH={service_path}", text)
            self.assertNotIn("__HUB_HOME__", text)
        boot = (self.units / "tmuxhub.service").read_text()
        self.assertIn("Type=oneshot", boot)
        self.assertIn("RemainAfterExit=yes", boot)
        self.assertIn(f"ExecStart={self.tools / 'python3'} {root}/hub up", boot)
        self.assertNotIn(f"ExecStart={root}/hub up", boot)
        self.assertIn("HUB_NO_AUTOUP=0", boot)
        self.assertIn("HUB_NO_ENSURE_DELIVERD=1", boot)
        self.assertIn("Wants=tmuxhub-ui.service tmuxhub-deliverd.service", boot)
        ui = (self.units / "tmuxhub-ui.service").read_text()
        self.assertIn("HUB_UI_PORT=", ui)
        self.assertIn(f"{root}/ui.py", ui)
        deliv = (self.units / "tmuxhub-deliverd.service").read_text()
        self.assertIn(f"{root}/hub deliverd --all", deliv)
        self.assertEqual(self.called(), "")
        self.assertIn("show-user", self.log_called())
        self.assertNotIn("enable-linger", self.log_called())
        self.assertNotIn("没有开启 linger", r.stdout)

    def test_linger_hint_does_not_run_enable_linger(self):
        root = self.tmp / "root-linger"
        env = self.env(extra={"FAKE_LINGER": "no"})
        r = self.install(root, "--no-register", "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("没有开启 linger", r.stdout)
        self.assertIn("登出后会话会停", r.stdout)
        self.assertIn("开机不自启", r.stdout)
        self.assertIn("loginctl enable-linger testuser", r.stdout)
        self.assertIn("show-user", self.log_called())
        self.assertNotIn("ENABLE-LINGER-CALLED", self.log_called())

    def test_systemd_registration_checks_every_return_code(self):
        root = self.tmp / "root-reg"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已注册 systemd --user", r.stdout)
        calls = self.called()
        self.assertIn("--user show-environment", calls)
        self.assertIn("--user daemon-reload", calls)
        for n in ("tmuxhub-ui.service", "tmuxhub-deliverd.service", "tmuxhub.service"):
            self.assertIn(f"--user enable {n}", calls)
            self.assertIn(f"--user restart {n}", calls)
        self.assertNotIn("enable-linger", self.log_called())

        # 某一步失败：绝不说已注册
        self.units = self.tmp / "units-fail"
        self.systemctl_log.unlink(missing_ok=True)
        root2 = self.tmp / "root-reg-fail"
        env = self.env(extra={"FAKE_SYSTEMD_FAIL_CMD": "--user enable tmuxhub-ui.service"})
        r2 = self.install(root2, "--skip-open", env=env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertNotIn("已注册 systemd --user", r2.stdout)
        self.assertIn("enable tmuxhub-ui 失败", r2.stdout)
        self.assertIn("没有启用开机自启", r2.stdout)
        self.assertIn("已改用 nohup 后台服务", r2.stdout)
        calls2 = self.called()
        for n in ("tmuxhub-ui.service", "tmuxhub-deliverd.service", "tmuxhub.service"):
            self.assertIn(f"--user stop {n}", calls2)
            self.assertIn(f"--user disable {n}", calls2)
        self.assertIn(f"{root2}/ui.py", self.nohup_called())
        self.assertTrue((root2 / "run" / "tmuxhub-ui.pid").is_file())

    def test_systemctl_bus_unreachable_falls_back_to_nohup_never_says_registered(self):
        root = self.tmp / "root-bus"
        env = self.env(extra={"FAKE_SYSTEMD_BUS_FAIL": "1"})
        r = self.install(root, "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--user show-environment", self.called())
        self.assertNotIn("已注册", r.stdout)
        self.assertIn("未找到可用的 systemd --user", r.stdout)
        self.assertFalse(list(self.units.glob("*.service")))
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertIn(f"{root}/hub deliverd --all", self.nohup_called())
        self.assertTrue((root / "run" / "tmuxhub-ui.pid").is_file())
        self.assertNotIn("没有开启 linger", r.stdout)

    # ---- 防抢 ----
    def test_wrong_home_refuses_with_and_without_systemctl(self):
        root = self.home / "tmuxhub"
        r = self.install(root, "--skip-open", env=self.env(real_home="/nonexistent-real-home"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("没有注册后台服务", r.stdout)
        self.assertEqual(self.called(), "")
        self.assertFalse((root / "run").exists())
        self.assertFalse(self.nohup_log.exists())

        (self.tools / "systemctl").unlink()
        self.units = self.tmp / "units-nosys"
        r2 = self.install(root, "--skip-open", env=self.env(real_home="/nonexistent-real-home"))
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("没有注册后台服务", r2.stdout)
        self.assertFalse((root / "run").exists())
        self.assertFalse(self.nohup_log.exists())
        self.assertFalse(list(self.units.glob("*.service")))

    def test_other_install_service_left_alone(self):
        first = self.tmp / "first"
        r = self.install(first, "--no-register", "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        before = {p.name: p.read_bytes() for p in self.units.glob("*.service")}
        self.assertEqual(len(before), 3)
        r2 = self.install(self.tmp / "second", "--skip-open", env=self.env())
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("已经属于另一份安装", r2.stdout)
        self.assertEqual({p.name: p.read_bytes() for p in self.units.glob("*.service")}, before)
        self.assertEqual(self.called(), "")
        r3 = self.install(first, "--no-register", "--skip-open", env=self.env())
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertNotIn("已经属于另一份安装", r3.stdout)

    # ---- 版本检查 ----
    def test_linux_rejects_old_python_and_tmux(self):
        root = self.tmp / "oldpy"
        _putbin(self.tools, "python3", "#!/bin/sh\nprintf 'Python 3.9.7\\n'\n")
        r = self.install(root, "--no-register", "--skip-open", env=self.env())
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("python3 版本太旧", out)
        self.assertIn("3.10", out)
        self.assertIn("3.9.7", out)
        self.assertFalse(root.exists())

        _putbin(self.tools, "python3", (
            "#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then printf 'Python 3.10.12\\n'; exit 0; fi\n"
            f"exec {shlex.quote(REAL_PY)} \"$@\"\n"))
        _putbin(self.tools, "tmux", "#!/bin/sh\nprintf 'tmux 2.9a\\n'\n")
        root2 = self.tmp / "oldtmux"
        r2 = self.install(root2, "--no-register", "--skip-open", env=self.env())
        self.assertNotEqual(r2.returncode, 0)
        out2 = r2.stdout + r2.stderr
        self.assertIn("tmux 版本太旧", out2)
        self.assertIn("3.0", out2)
        self.assertIn("2.9a", out2)

    # ---- 无 systemd：nohup + PID 文件（隔离 PATH，去掉假 systemctl，不会碰真 systemctl）----
    def test_no_systemd_uses_nohup_pid_files_and_says_no_boot_autostart(self):
        (self.tools / "systemctl").unlink()
        root = self.tmp / "root-nosys"
        e = self.env(extra={"SHELL": "/bin/sh"})
        r = self.install(root, "--skip-open", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("不支持开机自启", r.stdout)
        self.assertFalse(list(self.units.glob("*.service")))
        deadline = time.time() + 2
        while "nohup " not in self.nohup_called() and time.time() < deadline:
            time.sleep(0.05)
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertIn(f"{root}/hub deliverd --all", self.nohup_called())
        for name in ("tmuxhub-ui.pid", "tmuxhub-deliverd.pid"):
            p = root / "run" / name
            self.assertTrue(p.is_file())
            self.assertTrue(p.read_text().strip().isdigit())
        r2 = self.install(root, "--skip-open", env=e)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        deadline = time.time() + 2
        while self.nohup_called().count("nohup ") < 4 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.nohup_called().count("nohup "), 4)

    def test_no_systemd_stops_own_process_but_not_foreign_pid(self):
        (self.tools / "systemctl").unlink()
        root = self.tmp / "root-own"
        e = self.env(extra={"SHELL": "/bin/sh"})
        r = self.install(root, "--skip-open", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (root / "ui.py").write_text("import time\ntime.sleep(30)\n")
        owned = subprocess.Popen([REAL_PY, str(root / "ui.py")])
        # python -c 的参数里碰巧带本安装路径：不是本安装的脚本，不能停
        foreign = subprocess.Popen([REAL_PY, "-c", "import time; time.sleep(600)",  # 要比最慢的安装还久，不然会自己先退出
                                    str(root / "hub"), "deliverd", "--all"])

        def cleanup_proc(p):
            if p.poll() is None:
                p.kill()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        self.addCleanup(cleanup_proc, foreign)
        self.addCleanup(cleanup_proc, owned)
        (root / "run" / "tmuxhub-ui.pid").write_text(str(owned.pid))
        (root / "run" / "tmuxhub-deliverd.pid").write_text(str(foreign.pid))
        r2 = self.install(root, "--skip-open", env=e)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("跳过停止", r2.stdout)
        self.assertIsNone(foreign.poll())
        try:
            owned.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("属于本安装的旧进程没有被停掉")
        self.assertIsNotNone(owned.poll())

    # ---- 切换：nohup <-> systemd 不能同时两套 ----
    def test_switch_nohup_to_systemd_stops_old_own_process(self):
        (self.tools / "systemctl").unlink()
        root = self.tmp / "root-switch"
        e = self.env(extra={"SHELL": "/bin/sh"})
        r = self.install(root, "--skip-open", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (root / "ui.py").write_text("import time\ntime.sleep(30)\n")
        owned = subprocess.Popen([REAL_PY, str(root / "ui.py")])
        self.addCleanup(lambda: owned.poll() is None and owned.kill())
        (root / "run" / "tmuxhub-ui.pid").write_text(str(owned.pid))
        self._put_systemctl()
        r2 = self.install(root, "--skip-open", env=e)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("已注册 systemd --user", r2.stdout)
        try:
            owned.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("从 nohup 切到 systemd 时旧进程没有停掉")
        self.assertIsNotNone(owned.poll())
        self.assertFalse((root / "run" / "tmuxhub-ui.pid").exists())
        self.assertIn("--user daemon-reload", self.called())

    def test_switch_systemd_to_nohup_stops_old_own_services(self):
        root = self.tmp / "root-switch2"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(list(self.units.glob("*.service"))), 3)
        self.systemctl_log.unlink(missing_ok=True)
        env = self.env(extra={"FAKE_SYSTEMD_BUS_FAIL": "1"})
        r2 = self.install(root, "--skip-open", env=env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("未找到可用的 systemd --user", r2.stdout)
        self.assertNotIn("已注册", r2.stdout)
        calls = self.called()
        self.assertIn("--user show-environment", calls)
        for n in ("tmuxhub-ui.service", "tmuxhub-deliverd.service", "tmuxhub.service"):
            self.assertIn(f"--user stop {n}", calls)
            self.assertIn(f"--user disable {n}", calls)
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertTrue((root / "run" / "tmuxhub-ui.pid").is_file())

    def test_systemd_to_nohup_stop_failure_refuses_nohup_and_exits_nonzero(self):
        root = self.tmp / "root-stopfail"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.systemctl_log.unlink(missing_ok=True)
        env = self.env(extra={"FAKE_SYSTEMCTL_ALL_FAIL": "1"})
        r2 = self.install(root, "--skip-open", env=env)
        self.assertNotEqual(r2.returncode, 0)
        out = r2.stdout + r2.stderr
        self.assertIn("正常登录的终端里重跑", out)
        self.assertIn("没有启动 nohup", out)
        self.assertNotIn("不支持开机自启", out)
        self.assertNotIn("已注册", out)
        calls = self.called()
        self.assertIn("--user show-environment", calls)
        self.assertIn("--user stop tmuxhub-ui.service", calls)
        self.assertFalse(self.nohup_log.exists())
        self.assertFalse((root / "run").exists())

    def test_systemd_to_nohup_inactive_unit_stop_nonzero_is_not_fatal(self):
        root = self.tmp / "root-inactive"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.systemctl_log.unlink(missing_ok=True)
        env = self.env(extra={
            "FAKE_SYSTEMD_BUS_FAIL": "1",
            "FAKE_SYSTEMD_INACTIVE": "tmuxhub.service tmuxhub-ui.service tmuxhub-deliverd.service",
            "FAKE_SYSTEMD_STOP_FAIL": "1",
        })
        r2 = self.install(root, "--skip-open", env=env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        calls = self.called()
        self.assertIn("--user is-active tmuxhub-ui.service", calls)
        self.assertNotIn("--user stop", calls)
        self.assertFalse(any("停止旧 systemd 服务" in x for x in (r2.stdout + r2.stderr).splitlines()))
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertTrue((root / "run" / "tmuxhub-ui.pid").is_file())

    def test_disable_failure_continues_nohup_and_reminds_command_at_end(self):
        root = self.tmp / "root-dis-disable"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.systemctl_log.unlink(missing_ok=True)
        env = self.env(extra={
            "FAKE_SYSTEMD_BUS_FAIL": "1",
            "FAKE_SYSTEMD_DISABLE_FAIL": "tmuxhub-ui.service",
        })
        r2 = self.install(root, "--skip-open", env=env)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        out = r2.stdout
        self.assertIn("提示：停用旧 systemd 服务 tmuxhub-ui 失败", out)
        self.assertIn("提醒：这些旧 systemd 服务没能停用开机启动", out)
        self.assertIn("请手动运行：systemctl --user disable tmuxhub-ui.service", out)
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertTrue((root / "run" / "tmuxhub-ui.pid").is_file())

    def test_registration_waits_for_panel_and_deliverd_to_be_active(self):
        state = self.tmp / "sleepy.state"
        env = self.env(extra={
            "FAKE_SYSTEMD_SLEEPY_SERVICE": "tmuxhub-deliverd.service",
            "FAKE_SYSTEMD_SLEEP_FILE": str(state),
        })
        r = self.install(self.tmp / "root-sleepy", "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已注册 systemd --user", r.stdout)
        self.assertTrue(state.exists())
        checks = [x for x in self.called().splitlines() if x == "--user is-active tmuxhub-deliverd.service"]
        self.assertGreaterEqual(len(checks), 2)

    def test_service_that_starts_then_crashes_is_not_registered(self):
        env = self.env(extra={"FAKE_SYSTEMD_CRASHY": "tmuxhub-ui.service"})
        r = self.install(self.tmp / "root-crashy", "--skip-open", env=env)
        self.assertNotIn("已注册 systemd --user", r.stdout)
        self.assertIn("is-active 检查未通过", r.stdout)

    def test_registration_fails_when_deliverd_never_active(self):
        env = self.env(extra={"FAKE_SYSTEMD_INACTIVE": "tmuxhub-deliverd.service"})
        root = self.tmp / "root-inactive-reg"
        r = self.install(root, "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("已注册 systemd --user", r.stdout)
        self.assertIn("is-active 检查未通过", r.stdout)
        self.assertIn("已改用 nohup 后台服务", r.stdout)
        self.assertIn(f"{root}/ui.py", self.nohup_called())
        self.assertTrue((root / "run" / "tmuxhub-ui.pid").is_file())

    def test_no_systemd_nohup_missing_exits_nonzero_without_panel_hint(self):
        (self.tools / "systemctl").unlink()
        (self.tools / "nohup").unlink()
        root = self.tmp / "root-nonohup"
        r = self.install(root, "--skip-open", env=self.env())
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("现在没有后台服务", out)
        self.assertIn("找不到 nohup", out)
        self.assertNotIn("hub web", out)
        self.assertFalse((root / "run").exists())

    def test_pid_cmd_owned_backup_regex_requires_python_or_versioned_python(self):
        (self.tools / "systemctl").unlink()
        root = self.tmp / "root space pid"
        e = self.env(extra={"SHELL": "/bin/sh"})
        r = self.install(root, "--skip-open", env=e)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        _putbin(self.tools, "ps", "#!/bin/sh\nprintf '%s\\n' \"${FAKE_PS_CMD:-}\"\n")
        proc = subprocess.Popen(["/bin/sleep", "30"])
        def cleanup_proc(p):
            if p.poll() is None:
                p.kill()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        self.addCleanup(cleanup_proc, proc)
        for bad in ("/tmp/mypython3", "/tmp/python3_evil", "/tmp/notpython3.10"):
            (root / "run" / "tmuxhub-ui.pid").write_text(str(proc.pid))
            env = self.env(extra={"SHELL": "/bin/sh", "FAKE_PS_CMD": f"{bad} {root}/ui.py"})
            rb = self.install(root, "--skip-open", env=env)
            self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
            self.assertIn("跳过停止", rb.stdout)
            self.assertIsNone(proc.poll(), bad)
        (root / "run" / "tmuxhub-ui.pid").write_text(str(proc.pid))
        env = self.env(extra={"SHELL": "/bin/sh", "FAKE_PS_CMD": f"/tmp/python3.10 {root}/ui.py"})
        rg = self.install(root, "--skip-open", env=env)
        self.assertEqual(rg.returncode, 0, rg.stdout + rg.stderr)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail("合法解释器 python3.10 后紧跟脚本时旧进程应被停掉")
        self.assertIsNotNone(proc.poll())

    def test_auto_open_with_uninstalled_configured_browser_does_not_fail_install(self):
        root = self.tmp / "root-web-missing"
        root.mkdir(parents=True)
        (root / ".ui_token").write_text("tok-install-missing")
        (root / "config.json").write_text(json.dumps({"browser": "Edge"}))
        env = self.env()
        r = self.install(root, env=env)  # 不带 --skip-open，装完会执行 hub web
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("完成。下一步", r.stdout)
        self.assertIn("没有找到浏览器「Edge」", r.stdout)
        # 单独再跑一次 hub web，确认配置里已卸载的浏览器确实让 hub web 退出码为 1
        hout = subprocess.run(
            [str(self.tools / "python3"), str(root / "hub"), "web"],
            env={**env, "AGENTHUB_ROOT": str(root)}, capture_output=True, text=True, timeout=30)
        self.assertEqual(hout.returncode, 1, hout.stdout + hout.stderr)
        self.assertIn("没有找到浏览器「Edge」", hout.stdout + hout.stderr)

    def test_boot_session_step_failure_keeps_panel_and_deliverd(self):
        env = self.env(extra={"FAKE_SYSTEMD_FAIL_CMD": "--user restart tmuxhub.service"})
        r = self.install(self.tmp / "root-bootfail", "--skip-open", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("面板和投递器不受影响", r.stdout)
        self.assertIn("已注册 systemd --user", r.stdout)
        self.assertNotIn("--user stop tmuxhub-ui.service", self.called())
        self.assertEqual(self.nohup_called(), "")

    def test_systemd_registration_failure_and_fallback_failure_says_no_backend(self):
        # nohup 不可用：注册失败后停掉已启动 unit，起不回 nohup 就直说没有后台服务
        (self.tools / "nohup").unlink()
        root = self.tmp / "root-failfb1"
        env = self.env(extra={"FAKE_SYSTEMD_FAIL_CMD": "--user restart tmuxhub-ui.service"})
        r = self.install(root, "--skip-open", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("已注册 systemd --user", r.stdout)
        self.assertIn("现在没有后台服务", r.stdout)
        self.assertNotIn("hub web", r.stdout)
        self.assertIn("--user stop tmuxhub.service", self.called())
        self.assertFalse((root / "run").exists())

        # 假 nohup 立刻退出 1：同样算起不回来，退出码非零
        _putbin(self.tools, "nohup", "#!/bin/sh\nexit 1\n")
        self.units = self.tmp / "units-failfb2"
        self.systemctl_log.unlink(missing_ok=True)
        root2 = self.tmp / "root-failfb2"
        r2 = self.install(root2, "--skip-open", env=env)
        self.assertNotEqual(r2.returncode, 0)
        self.assertNotIn("已注册 systemd --user", r2.stdout)
        self.assertIn("现在没有后台服务", r2.stdout)
        self.assertNotIn("hub web", r2.stdout)

    def test_xdg_config_home_ignored_when_home_is_temporary(self):
        root = self.tmp / "root-xdg"
        real_xdg = self.tmp / "real-xdg-config"
        env = self.env(real_home="/nonexistent-real-home",
                       extra={"XDG_CONFIG_HOME": str(real_xdg)})
        r = subprocess.run(
            ["/bin/sh", str(INSTALL), "--root", str(root), "--bin-dir", str(self.tmp / "bl"),
             "--no-register", "--skip-open"], env=env, capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        fake_units = self.home / ".config" / "systemd" / "user"
        self.assertEqual(len(list(fake_units.glob("*.service"))), 3)
        self.assertFalse(list(real_xdg.rglob("*.service")))
        # HOME 是真家目录时仍尊重 XDG_CONFIG_HOME
        real_xdg2 = self.tmp / "real-xdg-config2"
        home2 = self.tmp / "home-real"
        home2.mkdir()
        env2 = self.env(extra={"HOME": str(home2), "XDG_CONFIG_HOME": str(real_xdg2)},
                        real_home=home2)
        root2 = self.tmp / "root-xdg2"
        r2 = subprocess.run(
            ["/bin/sh", str(INSTALL), "--root", str(root2), "--bin-dir", str(self.tmp / "bl2"),
             "--no-register", "--skip-open"], env=env2, capture_output=True, text=True, timeout=90)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(len(list((real_xdg2 / "systemd" / "user").glob("*.service"))), 3)
        self.assertFalse(list((home2 / ".config").rglob("*.service")))

    def test_python3_path_with_unsupported_chars_errors(self):
        for label, frag in (("single", "py'q"), ("double", 'py"q'),
                            ("backslash", "py\\q"), ("dollar", "py$q")):
            with self.subTest(char=label):
                pydir = self.tmp / f"py-{label}" / frag
                pydir.mkdir(parents=True)
                _putbin(pydir, "python3", "#!/bin/sh\nprintf 'Python 3.10.12\\n'\n")
                env = self.env(extra={"PATH": f"{pydir}{os.pathsep}{self.tools}"})
                root = self.tmp / f"root-py-{label}"
                self.units = self.tmp / f"units-py-{label}"
                r = self.install(root, "--no-register", "--skip-open", env=env)
                self.assertNotEqual(r.returncode, 0)
                out = r.stdout + r.stderr
                self.assertIn("python3 路径含 systemd 不支持的特殊字符", out)
                self.assertFalse(root.exists())
                self.assertFalse(list(self.units.glob("*.service")))

    def test_formal_install_has_no_test_home_backdoor(self):
        text = INSTALL.read_text()
        self.assertNotIn("TMUXHUB_TEST", text)
        self.assertNotIn("TEST_REAL_HOME", text)

    def test_readme_linux_uninstall_has_sessions_and_symlink(self):
        text = (util.ROOT / "README.zh-CN.md").read_text()
        idx = text.index("Linux（`systemd --user` 安装）停用")
        linux = text[idx:]
        self.assertIn("tmux kill-session -t hub-", linux)
        self.assertIn("rm -f ~/.local/bin/hub", linux)

    # ---- unit 特殊字符 ----
    @staticmethod
    def _unit_val(s, exec_mode=False):
        safe = re.fullmatch(r"[A-Za-z0-9_./:@+,-]+", s)
        esc = s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
        if exec_mode:
            esc = esc.replace("$", "$$")
        return esc if safe else f'"{esc}"'

    def test_unit_escapes_space_quote_dollar_percent_semicolon_per_char(self):
        for label, frag in (("space", "ro ot"), ("quote", "O'Brien"), ("dollar", "a$b"),
                            ("percent", "p%q"), ("semicolon", "a;b")):
            with self.subTest(char=label):
                self.units = self.tmp / f"units-{label}"
                root = self.tmp / f"root-{label}" / frag
                env = self.env()
                r = self.install(root, "--no-register", "--skip-open", env=env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                ui = (self.units / "tmuxhub-ui.service").read_text()
                boot = (self.units / "tmuxhub.service").read_text()
                deliv = (self.units / "tmuxhub-deliverd.service").read_text()
                self.assertIn(f"Environment=AGENTHUB_ROOT={self._unit_val(str(root))}", ui)
                self.assertIn(f"ExecStart={self._unit_val(str(self.tools / 'python3'))} "
                              f"{self._unit_val(str(root / 'ui.py'), exec_mode=True)}", ui)
                self.assertIn(f"ExecStart={self._unit_val(str(self.tools / 'python3'))} "
                              f"{self._unit_val(str(root / 'hub'), exec_mode=True)} up", boot)
                self.assertIn(f"{self._unit_val(str(root / 'hub'), exec_mode=True)} deliverd --all", deliv)
                service_path = f"{self.tmp / 'binlink'}:{self.home / '.local/bin'}:{self.tools}"
                self.assertIn(f"Environment=PATH={self._unit_val(service_path)}", ui)
                for text in (ui, boot, deliv):
                    self.assertNotIn("__HUB_HOME__", text)
                    self.assertNotIn("__HUB_BIN__", text)
                if label == "percent":
                    self.assertIn("%%q", ui)
                if label == "dollar":
                    self.assertIn("$$", ui)


class BootstrapLinuxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.SAFE_BASE, prefix="v121boot-"))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "tmuxhub"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        (self.repo / "bootstrap.sh").write_text(BOOT.read_text())
        (self.repo / "install.sh").write_text(
            "#!/bin/sh\n"
            "mkdir -p \"$AGENTHUB_ROOT\"\n"
            "printf '8765\\n' > \"$AGENTHUB_ROOT/.ui_port\"\n")

    def _minbin(self, pm):
        b = self.tmp / f"minbin-{pm}"
        b.mkdir()
        _putbin(b, "uname", "#!/bin/sh\nprintf 'Linux\\n'\n")
        _putbin(b, "dirname", "#!/bin/sh\n/usr/bin/dirname \"$@\"\n")
        calls = self.tmp / f"{pm}.log"
        _putbin(b, pm, f"#!/bin/sh\nprintf '{pm} %s\\n' \"$*\" >> {calls}\n")
        _putbin(b, "sudo", f"#!/bin/sh\nprintf 'sudo %s\\n' \"$*\" >> {self.tmp / 'sudo.log'}\n")
        return b, calls

    def _env(self, bindir, extra=None):
        e = {k: v for k, v in os.environ.items() if k not in ("HUB_HOME", "HUB_PROJECT")}
        e.update({
            "HOME": str(self.home), "AGENTHUB_ROOT": str(self.root),
            "PATH": str(bindir), "TMPDIR": str(self.tmp),
            "HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp"),
            "HUB_TMUX_SOCKET": "qa260-boot",
        })
        if extra:
            e.update(extra)
        return e

    def test_bootstrap_apt_only_prints_commands_never_sudo(self):
        b, calls = self._minbin("apt-get")
        r = subprocess.run(["/bin/sh", str(self.repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                           env=self._env(b), capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("sudo apt-get install -y tmux python3 git", out)
        self.assertIn("sudo apt-get update", out)
        self.assertIn("不会替你运行 sudo", out)
        self.assertNotIn("brew", out)
        self.assertFalse(calls.exists())
        self.assertFalse((self.tmp / "sudo.log").exists())

    def test_bootstrap_dnf_only_prints_commands_never_sudo(self):
        b, calls = self._minbin("dnf")
        r = subprocess.run(["/bin/sh", str(self.repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                           env=self._env(b), capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("sudo dnf install -y tmux python3 git", out)
        self.assertNotIn("brew", out)
        self.assertFalse(calls.exists())
        self.assertFalse((self.tmp / "sudo.log").exists())

    def _fullbin(self):
        b = self.tmp / "fullbin"
        b.mkdir()
        _putbin(b, "uname", "#!/bin/sh\nprintf 'Linux\\n'\n")
        _putbin(b, "tmux", "#!/bin/sh\nexit 0\n")
        _putbin(b, "git", "#!/bin/sh\nexit 0\n")
        _putbin(b, "python3", f"#!/bin/sh\nexec {shlex.quote(REAL_PY)} \"$@\"\n")
        for sh in ("zsh", "bash"):
            _putbin(b, sh, "#!/bin/sh\nprintf '%s' \"${HUB_TEST_LOGIN_PATH:-/usr/bin:/bin}\"\n")
        return b

    def test_bootstrap_shell_profiles_and_idempotent_marker(self):
        b = self._fullbin()
        cases = (("/bin/bash", ".bashrc"), ("/bin/zsh", ".zprofile"), ("/bin/sh", ".profile"))
        for i, (shell, filename) in enumerate(cases):
            with self.subTest(shell=shell):
                home = self.tmp / f"home-{i}"
                home.mkdir()
                target = home / filename
                target.write_bytes(b"export FOO=1")
                env = {k: v for k, v in os.environ.items() if k not in ("HUB_HOME", "HUB_PROJECT")}
                env.update({
                    "HOME": str(home), "AGENTHUB_ROOT": str(self.tmp / f"root-{i}"),
                    "PATH": f"{b}{os.pathsep}/usr/bin:/bin", "TMPDIR": str(self.tmp),
                    "SHELL": shell, "HUB_TEST_LOGIN_PATH": "/usr/bin:/bin",
                    "HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp"),
                    "HUB_TMUX_SOCKET": "qa260-boot",
                })
                r = subprocess.run(["/bin/sh", str(self.repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                                   env=env, cwd=str(self.repo), capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                data = target.read_bytes()
                self.assertTrue(data.startswith(b"export FOO=1\n"))
                self.assertEqual(data.count(b"# tmuxhub"), 1)
                self.assertTrue(data.endswith(b"\n"))
                self.assertIn(filename, r.stdout)
                self.assertNotIn("brew", r.stdout + r.stderr)
                r2 = subprocess.run(["/bin/sh", str(self.repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                                    env=env, cwd=str(self.repo), capture_output=True, text=True, timeout=60)
                self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
                self.assertEqual(target.read_bytes().count(b"# tmuxhub"), 1)

    def test_bootstrap_install_failure_is_reported_not_success(self):
        b = self._fullbin()
        (self.repo / "install.sh").write_text("#!/bin/sh\nexit 1\n")
        env = {k: v for k, v in os.environ.items() if k not in ("HUB_HOME", "HUB_PROJECT")}
        env.update({
            "HOME": str(self.home), "AGENTHUB_ROOT": str(self.root),
            "PATH": f"{b}{os.pathsep}/usr/bin:/bin", "TMPDIR": str(self.tmp),
            "SHELL": "/bin/bash", "HUB_TEST_LOGIN_PATH": "/usr/bin:/bin",
            "HUB_BACKUP_DIR": str(self.tmp / "backup"),
            "HUB_TMP_DIR": str(self.tmp / "tmp"),
            "HUB_TMUX_SOCKET": "qa271-boot",
        })
        r = subprocess.run(["/bin/sh", str(self.repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                           env=env, cwd=str(self.repo), capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        out = r.stdout + r.stderr
        self.assertIn("安装没有完成", out)
        self.assertIn("安装没有完成", out)
        self.assertNotIn("安装完成", out)
        self.assertNotIn("安装完成。下一步", out)


class CheckEnvAndShellTest(unittest.TestCase):
    def setUp(self):
        self.old_env = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.addCleanup(self._restore)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.addCleanup(setattr, sys, "platform", sys.platform)

    def _restore(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def _put(self, name, body):
        _putbin(self.bin, name, body)

    def _ui(self, platform="linux"):
        sys.platform = platform
        os.environ["PATH"] = str(self.bin)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp / "root")
        os.environ["HUB_BACKUP_DIR"] = str(self.tmp / "backup")
        os.environ["HUB_TMP_DIR"] = str(self.tmp / "tmp")
        return util.load_module(util.ROOT / "ui.py", dict(os.environ))

    def _base_fakes(self, py="Python 3.10.12", tmux="tmux 3.4"):
        self._put("python3", f"#!/bin/sh\nprintf '%s\\n' '{py}'\n")
        self._put("tmux", f"#!/bin/sh\nprintf '%s\\n' '{tmux}'\n")
        self._put("claude", "#!/bin/sh\necho '2.0.0'\n")
        self._put("git", "#!/bin/sh\necho 'git version 2.40.0'\n")

    def test_check_env_linux_apt_commands_and_versions(self):
        self._base_fakes()
        self._put("apt-get", "#!/bin/sh\nexit 0\n")
        ui = self._ui("linux")
        res = ui.check_env()
        self.assertTrue(res["ok"], res)
        items = {i["id"]: i for i in res["items"]}
        self.assertIn("apt-get install -y tmux", items["tmux"]["install"])
        self.assertIn("apt-get install -y python3", items["python3"]["install"])
        self.assertIn("apt-get install -y git", items["git"]["install"])
        self.assertEqual(items["python3"]["min_version"], "3.10")
        self.assertEqual(items["tmux"]["min_version"], "3.0")
        self.assertTrue(items["python3"]["version_ok"])
        self.assertTrue(items["tmux"]["version_ok"])

    def test_check_env_linux_dnf_old_versions_flagged(self):
        self._base_fakes(py="Python 3.9.18", tmux="tmux 2.9a")
        self._put("dnf", "#!/bin/sh\nexit 0\n")
        ui = self._ui("linux")
        res = ui.check_env()
        self.assertFalse(res["ok"])
        items = {i["id"]: i for i in res["items"]}
        self.assertIn("dnf install -y tmux", items["tmux"]["install"])
        self.assertIn("dnf install -y python3", items["python3"]["install"])
        self.assertFalse(items["python3"]["version_ok"])
        self.assertTrue(items["python3"]["too_old"])
        self.assertFalse(items["tmux"]["version_ok"])
        self.assertTrue(items["tmux"]["too_old"])

    def test_check_env_mac_is_byte_for_byte_original_shape(self):
        self._base_fakes(py="Python 3.9.6", tmux="tmux 3.4")
        self._put("tmux", "#!/bin/sh\ncase \"$1\" in -V) printf 'tmux 3.4\\n';; esac\nexit 0\n")
        ui = self._ui("darwin")
        res = ui.check_env()
        items = {i["id"]: i for i in res["items"]}
        self.assertEqual(set(items["python3"]),
                         {"found", "path", "version", "id", "name", "install", "optional"})
        self.assertNotIn("version_ok", items["python3"])
        self.assertEqual(items["tmux"]["version"], "")  # 原 Mac 用 --version，tmux 返回空
        self.assertTrue(res["ok"])
        self.assertEqual(items["tmux"]["install"], "brew install tmux")
        self.assertEqual(items["python3"]["install"], "brew install python3")
        self.assertEqual(items["git"]["install"], "xcode-select --install")
        self.assertEqual(items["iterm"]["install"], "brew install --cask iterm2")

    def test_hub_shell_falls_back_when_shell_empty(self):
        env = dict(os.environ)
        h = util.load_module(util.ROOT / "hub", env)
        h.build_launch = lambda name, a: "true"
        cmd = h.launch_shell("worker", {})
        self.assertIn("exec ${SHELL:-/bin/sh}", cmd)
        self.assertNotIn("exec $SHELL", cmd)
        captured = {}

        def fake_tmux(*args):
            captured["args"] = args
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        h.tmux = fake_tmux
        h.ensure_session = lambda: None
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            h.cmd_login(["claude"])
        self.assertIn("exec ${SHELL:-/bin/sh}", " ".join(captured["args"]))

    def test_hub_up_service_mode_skips_ensure_deliverd(self):
        import contextlib, io
        for service in (True, False):
            with self.subTest(service=service):
                if service:
                    os.environ["HUB_NO_ENSURE_DELIVERD"] = "1"
                    os.environ["HUB_NO_AUTOUP"] = "0"
                h = util.load_module(util.ROOT / "hub")
                self.assertNotIn("HUB_NO_ENSURE_DELIVERD", os.environ)
                if service:
                    self.assertNotIn("HUB_NO_AUTOUP", os.environ)
                    self.assertTrue(h._auto_start_allowed())  # 本进程自己仍按服务给的值
                calls = []
                h.ensure_session = lambda: None
                h.ensure_deliverd = lambda: calls.append(1) or False
                h.pane_pids = lambda: {}
                with contextlib.redirect_stdout(io.StringIO()):
                    h.cmd_up([]); h.cmd_up([])  # 同一个进程里可能调两次
                self.assertEqual(calls, [] if service else [1, 1])

    @unittest.skipUnless(shutil.which("tmux"), "需要 tmux")
    def test_service_variables_do_not_leak_into_tmux(self):
        tmp, env = util.isolated_env(HUB_NO_ENSURE_DELIVERD="1", HUB_NO_AUTOUP="0")
        self.addCleanup(util.safe_rmtree, tmp)
        full = {**os.environ, **env}
        sock = ["tmux", "-L", env["HUB_TMUX_SOCKET"]]
        self.addCleanup(subprocess.run, [*sock, "kill-server"], capture_output=True)
        r = subprocess.run([sys.executable, str(util.ROOT / "hub"), "up"], env=full, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        got = subprocess.run([*sock, "show-environment", "-g"], capture_output=True, text=True).stdout
        self.assertIn("PATH=", got)
        self.assertNotIn("HUB_NO_", got)

    def test_doctor_checks_linger_and_systemd_bus_on_linux(self):
        sc_log = self.tmp / "doctor-systemctl.log"
        lg_log = self.tmp / "doctor-loginctl.log"
        self._put("systemctl", f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(sc_log))}\nexit 0\n")
        self._put("loginctl", f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(lg_log))}\nprintf 'no\\n'\n")
        env = dict(os.environ)
        env.update({"PATH": str(self.bin), "AGENTHUB_ROOT": str(self.tmp / "root"),
                    "HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp"),
                    "USER": "testuser", "LOGNAME": "testuser"})
        os.environ.update(env)
        sys.platform = "linux"
        h = util.load_module(util.ROOT / "hub", env)
        problems = h.doctor_findings()
        self.assertTrue(any("没有开启 linger" in p and "loginctl enable-linger" in p for p in problems), problems)
        self.assertIn("show-user testuser", lg_log.read_text())
        self.assertNotIn("enable-linger", lg_log.read_text())
        self.assertIn("--user show-environment", sc_log.read_text())
        # 用户总线连不上时按没有 systemd 处理
        self._put("systemctl", f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(sc_log))}\nexit 1\n")
        problems2 = h.doctor_findings()
        self.assertTrue(any("没有可用的 systemd --user" in p for p in problems2), problems2)
        self.assertFalse(any("没有开启 linger" in p for p in problems2), problems2)


if __name__ == "__main__":
    unittest.main()
