"""#1.3.0 hub migrate-home：在假 HOME 里真搬。面板、投递器真起真停，会话在单独的 tmux 里真跑。"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import util

FAKE_CTL = '''#!{py}
import os, plistlib, signal, subprocess, sys, time, json
# 假的服务管理器：按服务文件真的起停进程，只认本目录登记的 pid
D = {d!r}
a = [x for x in sys.argv[1:] if x != "--user"]
open(os.path.join(D, "calls"), "a").write(" ".join(a) + "\\n")
fail = os.environ.get("FAKE_CTL_FAIL", "")
def key(n): return os.path.join(D, os.path.basename(n) + ".pid")
def parse(n):
    if n.endswith(".plist"):
        p = plistlib.load(open(n, "rb")); return p["ProgramArguments"], p["EnvironmentVariables"]
    import shlex
    env, cmd = {{}}, []
    for l in open(os.path.join({units!r}, n)):
        if l.startswith("Environment="):
            k, _, v = shlex.split(l[12:])[0].partition("="); env[k] = v
        if l.startswith("ExecStart="): cmd = shlex.split(l[10:])
    return cmd, env
def alive(n):
    try: pid = int(open(key(n)).read()); os.kill(pid, 0); return pid
    except (OSError, ValueError): return 0
def stop(n):
    pid = alive(n)
    if pid:
        os.kill(pid, 15)
        for _ in range(100):
            if not alive(n): break
            time.sleep(0.05)
        else: os.kill(pid, 9)
def start(n):
    cmd, env = parse(n)
    log = open(os.path.join(D, "svc.log"), "a")
    if os.fork(): return
    os.setsid()
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP): signal.signal(s, signal.SIG_DFL)  # 真的服务管理器不会把调用方的“忽略信号”传给服务
    for i in (0, 1, 2): os.dup2(os.open(os.devnull, os.O_RDWR), i)  # 不占住调用方的管道
    p = subprocess.Popen(cmd, env=dict(os.environ, **env), stdout=log, stderr=log, stdin=subprocess.DEVNULL)
    open(key(n), "w").write(str(p.pid)); os._exit(0 if p.wait() else 0)
op, name = a[0], (a[1] if len(a) > 1 else "")
if fail and fail in " ".join(a): sys.exit("fake failure")
if op in ("load", "restart"): stop(name); start(name)
elif op in ("unload", "stop"): stop(name)
elif op == "is-active": sys.exit(0 if alive(name) else 3)
elif op == "is-enabled": sys.exit(1 if name in os.environ.get("FAKE_CTL_DISABLED", "").split() else 0)
'''


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class MoveHome(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="mv-")))
        self.home = self.tmp / "h"
        self.old, self.new = self.home / "agenthub", self.home / "tmuxhub"
        self.linux = sys.platform != "darwin"
        self.units = self.home / (".config/systemd/user" if self.linux else "Library/LaunchAgents")
        (self.home / ".local/bin").mkdir(parents=True)
        self.units.mkdir(parents=True)
        self.ctl = self.tmp / "ctl"
        self.ctl.write_text(FAKE_CTL.format(py=sys.executable, d=str(self.tmp), units=str(self.units)))
        self.ctl.chmod(0o755)
        self.port = free_port()
        self.sock = f"mv{os.getpid()}-{time.time_ns() % 100000}"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("HUB_", "AGENTHUB_", "TMUXHUB_")) and k not in ("CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME")}
        self.env.update(HOME=str(self.home), HUB_TMUX_SOCKET=self.sock, HUB_SERVICE_CTL=str(self.ctl),
                        HUB_BACKUP_DIR=str(self.tmp / "bk"), HUB_TMP_DIR=str(self.tmp / "t"),
                        HUB_NOTIFY="0", HUB_WATCHDOG="0", HUB_QUOTA_RESUME="0", HUB_NO_AUTOUP="1", HUB_LANG="zh")
        self.addCleanup(self.clean)
        self.install()

    def clean(self):
        for p in self.tmp.glob("*.pid"):
            try:
                os.kill(int(p.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass
        subprocess.run(["tmux", "-L", self.sock, "kill-server"], capture_output=True)
        util.safe_rmtree(self.tmp)

    def install(self):
        """照 1.2.3 的样子摆好：旧目录、旧服务名、旧变量。"""
        env = dict(self.env, AGENTHUB_ROOT=str(self.old), HUB_UI_PORT=str(self.port))
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--no-launchd", "--bin-dir", str(self.home / ".local/bin")],
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        (self.old / ".ui_port").write_text(f"{self.port}\n")
        (self.old / "log").mkdir(exist_ok=True)
        (self.old / "hooks.local.json").write_text("{}")
        for base, args in (("-ui", ["ui.py"]), ("-deliverd", ["hub", "deliverd", "--all"]), ("", ["hub", "up"])):
            cmd = [sys.executable, str(self.old / args[0]), *args[1:]]
            e = {"AGENTHUB_ROOT": str(self.old), "HUB_UI_PORT": str(self.port)}
            if self.linux:
                (self.units / f"agenthub{base}.service").write_text(
                    "[Unit]\nDescription=AgentHub x\nAfter=agenthub-ui.service\n[Service]\n"
                    + "".join(f"Environment={k}={v}\n" for k, v in e.items()) + "ExecStart=" + " ".join(cmd) + "\n")
            else:
                import plistlib
                (self.units / f"local.agenthub{base}.plist").write_bytes(plistlib.dumps(
                    {"Label": "local.agenthub" + base, "ProgramArguments": cmd, "EnvironmentVariables": e}))
        # 默认大总管的工作目录就是安装目录；Claude 按真实路径存聊天记录
        hq = self.old / "projects/hq/agents.json"
        d = json.loads(hq.read_text()) if hq.exists() else {"agents": {}}
        d["agents"]["chief"] = {"kind": "claude", "cwd": str(self.old), "session_id": "s1", "stopped": True}
        hq.write_text(json.dumps(d))
        self.enc = lambda p: "".join(c if c.isalnum() and c.isascii() else "-" for c in str(p))
        t = self.home / ".claude/projects" / self.enc(self.old)
        t.mkdir(parents=True)
        (t / "s1.jsonl").write_text("旧聊天\n")
        (self.home / ".claude/settings.json").write_text(json.dumps(
            {"statusLine": {"command": f"python3 {self.old}/statusline.py"}, "x": f"{self.old}-src/keep"}))

    def svc(self, prefix, base):
        return self.units / (f"{prefix}{base}.service" if self.linux else f"local.{prefix}{base}.plist")

    def ctl_run(self, op, base, prefix="agenthub"):
        f = self.svc(prefix, base)
        subprocess.run([str(self.ctl), op, f.name if self.linux else str(f)], env=self.env, check=True)

    def panel(self):
        import urllib.request
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    f"http://127.0.0.1:{self.port}/", timeout=2) as r:
                return r.status == 200
        except OSError:
            return False

    def until(self, ok, sec=20):
        end = time.time() + sec
        while time.time() < end:
            if ok():
                return True
            time.sleep(0.2)
        return False

    def start_all(self):
        self.ctl_run("restart" if self.linux else "load", "-ui")
        self.ctl_run("restart" if self.linux else "load", "-deliverd")
        self.assertTrue(self.until(self.panel), "面板没起来：" + (self.tmp / "svc.log").read_text()[-800:])
        self.assertTrue(self.until(lambda: (self.old / ".deliverd.pid").exists()))
        # 一个一直从旧路径调钩子的会话：搬家途中哪怕断一下，也会记进 gap
        loop = (f"while :; do echo '{{\"hook_event_name\":\"Stop\"}}' | HUB_AGENT=w HUB_HOME={self.old}/projects/hq "
                f"AGENTHUB_ROOT={self.old} {sys.executable} {self.old}/hooks.py || echo bad >> {self.tmp}/gap; "
                f"echo x >> {self.tmp}/beat; done")
        subprocess.run(["tmux", "-L", self.sock, "new-session", "-d", "-s", "hub-hq", "-n", "w", "sh", "-c", loop],
                       env=self.env, check=True)
        self.assertTrue(self.until(lambda: (self.tmp / "beat").exists()))

    def panes(self):
        return subprocess.run(["tmux", "-L", self.sock, "list-panes", "-a", "-F", "#{session_name}:#{window_id}:#{pane_pid}"],
                              capture_output=True, text=True).stdout.split()

    def move(self, *a, **extra):
        return subprocess.run([sys.executable, str(self.home / ".local/bin/hub"), "migrate-home", *a],
                              env=dict(self.env, **extra), capture_output=True, text=True, timeout=120)

    def state(self):
        """目录外、服务外所有会被改的东西的样子，退回后必须一模一样。"""
        out = {}
        for f in [*self.units.iterdir(), self.home / ".claude/settings.json", self.old / "hooks.local.json", self.old / "projects.json"]:
            st = f.stat()
            out[str(f)] = (f.read_bytes(), st.st_mode, st.st_uid)
        out["link"] = os.readlink(self.home / ".local/bin/hub")
        out["claude"] = sorted(p.name for p in (self.home / ".claude/projects").iterdir())
        out["home"] = sorted(p.name for p in self.home.iterdir()
                             if not p.name.startswith("tmuxhub-backup-") and p.name != ".tmuxhub-move.lock")
        out["ino"] = os.lstat(self.old).st_ino
        return out

    def test_dry_run_changes_nothing(self):
        was = self.state()
        r = self.move("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        for w in ("备份", "停掉面板和投递器", "对换", "聊天记录", "核对", "什么都没改"):
            self.assertIn(w, r.stdout)
        self.assertEqual(was, self.state())
        self.assertFalse((self.tmp / "calls").exists(), "预演不许碰服务")

    def test_real_move_with_running_session(self):
        self.start_all()
        panes, ino = self.panes(), os.lstat(self.old).st_ino
        lock = os.stat(self.old / "hooks.local.json")
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(os.readlink(self.old), "tmuxhub")
        self.assertEqual(os.lstat(self.new).st_ino, ino, "必须是原来那个目录，不是复制品")
        now = os.stat(self.new / "hooks.local.json")
        self.assertEqual((lock.st_ino, lock.st_uid, lock.st_mode), (now.st_ino, now.st_uid, now.st_mode))
        self.assertEqual(panes, self.panes(), "会话窗口不许变")
        self.assertTrue(self.panel())
        self.assertFalse([f for f in self.units.iterdir() if "agenthub" in f.name])
        for b in ("", "-ui", "-deliverd"):
            raw = self.svc("tmuxhub", b).read_text()
            self.assertIn(f"{self.new}/", raw)
            self.assertNotIn(str(self.old), raw)
            self.assertIn("TMUXHUB_ROOT", raw)
        calls = (self.tmp / "calls").read_text()
        up = self.svc("tmuxhub", "")
        self.assertNotIn(f"load {up}\n", calls, "不能顺手把停着的会话拉起来")
        self.assertNotIn(f"restart {up.name}\n", calls)
        s = (self.home / ".claude/settings.json").read_text()
        self.assertIn(f"{self.new}/statusline.py", s)
        self.assertIn(f"{self.old}-src/keep", s, "名字相近的别的目录不许改")
        self.assertEqual((self.home / ".claude/projects" / self.enc(self.new) / "s1.jsonl").read_text(), "旧聊天\n")
        self.assertEqual(os.readlink(self.home / ".local/bin/hub"), str(self.new / "hub"))
        n = len((self.tmp / "beat").read_text())
        self.assertTrue(self.until(lambda: len((self.tmp / "beat").read_text()) > n), "搬后会话还要能继续跑")
        self.assertFalse((self.tmp / "gap").exists(), "搬家途中旧路径断过")
        for root in (None, self.old, self.new):  # 三种写法都认到同一份安装
            env = dict(self.env) if root is None else dict(self.env, AGENTHUB_ROOT=str(root))
            v = subprocess.run([sys.executable, str(self.old / "hub"), "project", "ls"], env=env, capture_output=True, text=True)
            self.assertIn("hq", v.stdout + v.stderr)
        b = next(self.home.glob("tmuxhub-backup-*"))
        self.assertEqual(b.stat().st_mode & 0o777, 0o700)
        self.assertTrue((b / "agenthub/projects.json").is_file())
        self.assertFalse([p for p in b.rglob("*") if p.name.startswith(".ui_") and p.name != ".ui_port"], "备份里不许有口令")
        self.assertFalse((self.home / ".tmuxhub-move.json").exists())
        again = self.move()
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("已经搬过了", again.stderr)

    # 九步逐个出错，分三组写，方便同时跑
    def test_failure_rolls_back_early_steps(self):
        self.check_step_failures("do_backup", "do_stop", "do_swap")

    def test_failure_rolls_back_middle_steps(self):
        self.check_step_failures("do_services", "do_link", "do_texts")

    def test_failure_rolls_back_late_steps(self):
        self.check_step_failures("do_transcripts", "do_start", "do_verify")

    def check_step_failures(self, *steps):
        self.start_all()
        was, panes = self.state(), self.panes()
        for step in steps:
            with self.subTest(step=step):
                # 该步做完以后再出错，退回最难的情况
                code = ("import sys, os; sys.path.insert(0, sys.argv[1]); import hubmove, hubroot, subprocess\n"
                        "M = hubmove.Move; f = getattr(M, sys.argv[2])\n"
                        "def bad(self): f(self); raise OSError('故意出错')\n"
                        "setattr(M, sys.argv[2], bad)\n"
                        "t = lambda *a: subprocess.run(['tmux', '-L', os.environ['HUB_TMUX_SOCKET'], *a], capture_output=True, text=True)\n"
                        "sys.exit(M(hubroot, t, '').run(hubroot.find_root()))")
                r = subprocess.run([sys.executable, "-c", code, str(util.ROOT), step], env=self.env,
                                   capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("已完整退回", r.stdout, r.stdout + r.stderr)
                self.assertEqual(was, self.state())
                self.assertEqual(panes, self.panes())
                self.assertTrue(self.panel())
        self.assertFalse((self.tmp / "gap").exists(), "退回途中旧路径断过")

    CODE = ("import sys, os, signal; sys.path.insert(0, sys.argv[1]); import hubmove, hubroot, subprocess\n"
            "M = hubmove.Move; f = getattr(M, sys.argv[2])\n"
            "def bad(self):\n"
            "    f(self)\n"
            "    BAD\n"
            "setattr(M, sys.argv[2], bad)\n"
            "t = lambda *a: subprocess.run(['tmux', '-L', os.environ['HUB_TMUX_SOCKET'], *a], capture_output=True, text=True)\n"
            "sys.exit(M(hubroot, t, '').run(hubroot.find_root()))")

    def test_killed_halfway_then_run_again_restores(self):
        """强杀等于断电：没机会退回。再运行一次要认出停在半路，退回原样，不能说“已经搬过了”。"""
        self.start_all()
        was, panes = self.state(), self.panes()
        for step in ("do_stop", "do_swap", "do_services", "do_texts", "do_start"):
            with self.subTest(step=step):
                r = subprocess.run([sys.executable, "-c", self.CODE.replace("BAD", "os.kill(os.getpid(), signal.SIGKILL)"),
                                    str(util.ROOT), step], env=self.env, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, -9, r.stdout + r.stderr)
                d = self.move("--dry-run")
                self.assertIn("停在了半路", d.stdout)
                env = {k: v for k, v in self.env.items() if k != "HUB_SERVICE_CTL"}  # 换了环境：不许碰真服务
                r = subprocess.run([sys.executable, str(util.ROOT / "hub"), "migrate-home"], env=env,
                                   capture_output=True, text=True, timeout=60)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("不敢动后台服务", r.stdout + r.stderr)
                r = self.move()
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("已完整退回", r.stdout)
                self.assertEqual(was, self.state())
                self.assertEqual(panes, self.panes())
                self.assertTrue(self.panel())
        r = self.move()  # 退回以后还能正常搬
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("搬好了", r.stdout)

    def test_terminal_closed_halfway_rolls_back(self):
        """真的关掉终端：打印会报错、还会收到挂断信号，照样要退回。"""
        import pty
        self.start_all()
        was = self.state()
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe(sys.executable, [sys.executable, "-c", self.CODE.replace("BAD", "__import__('time').sleep(30)"),
                                        str(util.ROOT), "do_swap"], self.env)
        self.assertTrue(self.until(lambda: self.old.is_symlink()))
        time.sleep(0.5)
        os.close(fd)
        end = time.time() + 40
        done = 0
        while not done and time.time() < end:
            done, status = os.waitpid(pid, os.WNOHANG)
            time.sleep(0.2)
        self.assertEqual(done, pid, "没有自己结束")
        self.assertEqual(was, self.state())
        self.assertTrue(self.panel())
        log = next(self.home.glob("tmuxhub-backup-*")) / "move.log"
        self.assertIn("已完整退回", log.read_text())

    def test_stopped_services_stay_stopped(self):
        """用户自己停掉的面板和投递器，搬家不替用户开。"""
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = (self.tmp / "calls").read_text().splitlines() if (self.tmp / "calls").exists() else []
        self.assertFalse([c for c in calls if c.split()[0] in ("load", "restart")])
        self.assertFalse(self.panel())

    @unittest.skipUnless(sys.platform.startswith("linux"), "只有 Linux 的服务要登记自启")
    def test_disabled_service_stays_disabled(self):
        self.env["FAKE_CTL_DISABLED"] = "agenthub.service"
        self.start_all()
        r = self.move()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = (self.tmp / "calls").read_text().splitlines()
        self.assertNotIn("enable tmuxhub.service", calls)
        self.assertIn("enable tmuxhub-ui.service", calls)

    def test_existing_new_transcript_dir_gets_the_session(self):
        d = self.home / ".claude/projects" / self.enc(self.new)
        d.mkdir()
        (d / "other.jsonl").write_text("别的\n")
        self.assertEqual(self.move().returncode, 0)
        self.assertEqual((d / "s1.jsonl").read_text(), "旧聊天\n")
        self.assertEqual((d / "other.jsonl").read_text(), "别的\n")

    def test_service_start_failure_rolls_back(self):
        self.start_all()
        was = self.state()
        r = self.move(FAKE_CTL_FAIL=("restart " if self.linux else "load ") + (
            "tmuxhub-ui.service" if self.linux else str(self.svc("tmuxhub", "-ui"))))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("已完整退回", r.stdout)
        self.assertEqual(was, self.state())
        self.assertTrue(self.panel())

    def test_refuses_when_unsure(self):
        self.new.mkdir()
        (self.new / "README.md").write_text("源码")
        r = self.move()
        self.assertIn("已经存在", r.stderr)
        (self.new / "README.md").unlink()
        self.new.rmdir()
        f = self.svc("agenthub", "-ui")
        raw = f.read_text()
        f.write_text(raw.replace(str(self.old), "/other/agenthub"))
        r = self.move()
        self.assertIn("属于别的安装", r.stderr)
        self.assertFalse(self.old.is_symlink())

    def test_real_services_untouched_when_home_is_fake(self):
        """HOME 是假的又没给演练用的服务管理器：绝不许调用真的 launchctl/systemctl。"""
        env = {k: v for k, v in self.env.items() if k != "HUB_SERVICE_CTL"}
        bind = self.tmp / "bin"
        bind.mkdir()
        for n in ("launchctl", "systemctl"):
            (bind / n).write_text(f"#!/bin/sh\necho called >> {self.tmp}/real\n")
            (bind / n).chmod(0o755)
        env["PATH"] = f"{bind}:{env['PATH']}"
        r = subprocess.run([sys.executable, str(self.home / ".local/bin/hub"), "migrate-home"], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.tmp / "real").exists())


if __name__ == "__main__":
    unittest.main()
