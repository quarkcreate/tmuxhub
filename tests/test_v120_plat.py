"""1.2.0 平台小模块：Mac 行为不变、Linux secret-tool/notify-send/xdg-open、大小写、系统目录、ps、规则、env 文件。"""
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import util


class PlatBase(unittest.TestCase):
    def setUp(self):
        self.old_env = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        (self.tmp / "backup").mkdir(exist_ok=True)
        (self.tmp / "tmp").mkdir(exist_ok=True)
        self.env = env
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self.old_path}"
        self.addCleanup(self._restore_env)
        self.plat = util.load_module(util.ROOT / "hubplat.py", dict(os.environ))

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def platform(self, name):
        self.addCleanup(setattr, sys, "platform", sys.platform)
        sys.platform = name

    def putbin(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        return p

    def hub(self):
        return util.load_hub(dict(os.environ))

    def ui(self):
        return util.load_module(util.ROOT / "ui.py", dict(os.environ))


class SecretToolTest(PlatBase):
    def _fake_st(self):
        return self.putbin("secret-tool", """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done >> "$FAKE_ST_ARGS"
if [ "$FAKE_ST_MODE" = "locked" ]; then echo "Cannot unlock keyring: locked" >&2; exit 1; fi
if [ "$FAKE_ST_MODE" = "nologin" ]; then echo "secret-tool: Object does not exist at path “/org/freedesktop/secrets/collection/login”" >&2; exit 1; fi
if [ "$FAKE_ST_MODE" = "slow" ]; then sleep 1; exit 0; fi
case "$1" in
  lookup) printf '%s' "${FAKE_KEY:-}"; exit 0;;
  store) cat > "$FAKE_ST_STDIN"; exit 0;;
esac
exit 1
""")

    def test_linux_secret_tool_store_get_and_shared_readers(self):
        self.platform("linux")
        self._fake_st()
        os.environ["FAKE_ST_ARGS"] = str(self.tmp / "st.args")
        os.environ["FAKE_ST_STDIN"] = str(self.tmp / "st.stdin")
        key = "sk-fake-secret-123"
        ok, msg = self.plat.secret_set("deepseek", key)
        self.assertTrue(ok, msg)
        args = (self.tmp / "st.args").read_text().splitlines()
        self.assertEqual(args[0], "store")
        self.assertIn("service", args)
        self.assertIn("agenthub", args)
        self.assertIn("account", args)
        self.assertIn("deepseek", args)
        self.assertNotIn(key, "\n".join(args))
        self.assertEqual((self.tmp / "st.stdin").read_text(), key)
        os.environ["FAKE_KEY"] = key
        self.assertEqual(self.plat.secret_get("deepseek"), key)
        args = (self.tmp / "st.args").read_text().splitlines()
        self.assertIn("lookup", args)
        self.assertNotIn(key, "\n".join(args))
        # hub 与 ui 读法合成一份，都走 secret-tool
        (self.tmp / "st.args").write_text("")
        h = self.hub()
        self.assertEqual(h.keychain_get("deepseek"), key)
        self.assertEqual((self.tmp / "st.args").read_text().splitlines()[0], "lookup")
        (self.tmp / "st.args").write_text("")
        u = self.ui()
        self.assertEqual(u.provider_key("deepseek"), key)
        self.assertEqual((self.tmp / "st.args").read_text().splitlines()[0], "lookup")

    def test_linux_missing_secret_tool_and_locked_are_distinct_plain_messages(self):
        self.platform("linux")
        os.environ["PATH"] = str(self.bin)  # 没有 secret-tool
        ok, msg = self.plat.secret_set("deepseek", "sk-fake")
        self.assertFalse(ok)
        self.assertIn("secret-tool", msg)
        self.assertTrue("安装" in msg or "libsecret" in msg, msg)
        self.assertIsNone(self.plat.secret_get("deepseek"))
        self._fake_st()
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{self.old_path}"
        for mode in ("locked", "nologin"):  # nologin 是真 Ubuntu 上没有登录密钥库时的原文
            os.environ["FAKE_ST_MODE"] = mode
            ok2, msg2 = self.plat.secret_set("deepseek", "sk-fake")
            self.assertFalse(ok2)
            self.assertIn("解锁", msg2)
            self.assertNotIn("安装", msg2)
            self.assertNotIn("Object", msg2)

    def test_secret_tool_timeout(self):
        self.platform("linux")
        self._fake_st()
        os.environ["FAKE_ST_MODE"] = "slow"
        self.addCleanup(setattr, self.plat, "SECRET_STORE_TIMEOUT", self.plat.SECRET_STORE_TIMEOUT)
        self.plat.SECRET_STORE_TIMEOUT = 0.1
        ok, msg = self.plat.secret_set("deepseek", "sk-fake")
        self.assertFalse(ok)
        self.assertTrue("超时" in msg or "timeout" in msg.lower(), msg)


class MacBehaviorTest(PlatBase):
    def test_mac_security_argv_and_stdin_unchanged(self):
        self.platform("darwin")
        self.putbin("security", """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done >> "$FAKE_SEC_ARGS"
case "$1" in
  find-generic-password) printf '%s' "${FAKE_KEY:-}"; exit 0;;
  -i) cat > "$FAKE_SEC_STDIN"; exit 0;;
esac
exit 1
""")
        os.environ["FAKE_SEC_ARGS"] = str(self.tmp / "sec.args")
        os.environ["FAKE_SEC_STDIN"] = str(self.tmp / "sec.stdin")
        os.environ["FAKE_KEY"] = "sk-fake-mac"
        h = self.hub()
        self.assertEqual(h.keychain_get("deepseek"), "sk-fake-mac")
        self.assertEqual((self.tmp / "sec.args").read_text().splitlines(),
                         ["find-generic-password", "-s", "agenthub", "-a", "deepseek", "-w"])
        (self.tmp / "sec.args").write_text("")
        ok, _ = h.keychain_set("deepseek", "sk-fake-mac")
        self.assertTrue(ok)
        self.assertEqual((self.tmp / "sec.args").read_text().splitlines(), ["-i"])
        self.assertEqual((self.tmp / "sec.stdin").read_text(),
                         "add-generic-password -U -s agenthub -a deepseek -w sk-fake-mac\n")
        # ui.py 也用同一份 security 读法
        (self.tmp / "sec.args").write_text("")
        u = self.ui()
        self.assertEqual(u.provider_key("deepseek"), "sk-fake-mac")
        self.assertEqual((self.tmp / "sec.args").read_text().splitlines(),
                         ["find-generic-password", "-s", "agenthub", "-a", "deepseek", "-w"])

    def test_mac_keychain_waits_for_the_user(self):
        # 钥匙串可能正弹窗等人点“允许”：Mac 上不能设超时
        self.platform("darwin")
        seen = []
        self.addCleanup(setattr, subprocess, "run", subprocess.run)
        subprocess.run = lambda a, **k: seen.append((a[0], k.get("timeout"))) or subprocess.CompletedProcess(a, 0, "x", "")
        self.plat.secret_get("deepseek")
        self.plat.secret_set("deepseek", "sk-fake")
        self.assertEqual(seen, [("security", None), ("security", None)])

    def test_mac_open_argv_unchanged(self):
        self.platform("darwin")
        log = self.tmp / "open.args"
        self.putbin("open", "#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done >> \"$FAKE_OPEN_ARGS\"\n")
        os.environ["FAKE_OPEN_ARGS"] = str(log)
        self.assertTrue(self.plat.open_url("http://127.0.0.1:9/x"))
        self.assertEqual(log.read_text().splitlines(), ["http://127.0.0.1:9/x"])
        log.write_text("")
        self.assertTrue(self.plat.open_path("/tmp/dir"))
        self.assertEqual(log.read_text().splitlines(), ["--", "/tmp/dir"])
        log.write_text("")
        self.assertTrue(self.plat.reveal_path("/tmp/dir/a.txt"))
        self.assertEqual(log.read_text().splitlines(), ["-R", "--", "/tmp/dir/a.txt"])

    def test_mac_open_failure_is_reported_and_never_shows_token(self):
        # 真 open 打不开时：退出码 1，并把完整网址写进报错
        self.putbin("open", "#!/bin/sh\necho \"No application knows how to open URL $*\"\n"
                            "echo \"No application knows how to open URL $*\" >&2\nexit 1\n")
        code = ("import sys; sys.platform = 'darwin'; sys.path.insert(0, sys.argv[1]); import hubplat; "
                "print(hubplat.open_url('http://127.0.0.1:9/#token=FAKETOKEN'), "
                "hubplat.open_path('/tmp/FAKETOKEN'), hubplat.reveal_path('/tmp/FAKETOKEN'))")
        r = subprocess.run([sys.executable, "-c", code, str(util.ROOT)], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.stdout.strip(), "False False False", r.stderr)
        self.assertNotIn("FAKETOKEN", r.stdout + r.stderr)


class LinuxOpenNotifyTest(PlatBase):
    def test_linux_xdg_open_modes_and_no_opener_never_prints_url(self):
        self.platform("linux")
        log = self.tmp / "xdg.args"
        self.putbin("xdg-open", "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$FAKE_XDG_ARGS\"\n")
        os.environ["FAKE_XDG_ARGS"] = str(log)
        os.environ.pop("HUB_OPEN_CMD", None); os.environ.pop("WAYLAND_DISPLAY", None)
        os.environ["DISPLAY"] = ":0"
        self.assertTrue(self.plat.open_url("https://example.test/x"))
        self.assertEqual(log.read_text().splitlines(), ["https://example.test/x"])
        log.write_text("")
        self.assertTrue(self.plat.open_path("/tmp/dir"))
        self.assertEqual(log.read_text().splitlines(), ["/tmp/dir"])
        log.write_text("")
        self.assertTrue(self.plat.reveal_path("/tmp/dir/a.txt"))
        self.assertEqual(log.read_text().splitlines(), ["/tmp/dir"])
        # 命令报错、没有图形界面：都要如实说没打开
        self.putbin("xdg-open", "#!/bin/sh\nexit 3\n")
        self.assertFalse(self.plat.open_url("https://example.test/x"))
        self.putbin("xdg-open", "#!/bin/sh\nexit 0\n")
        self.assertTrue(self.plat.open_url("https://example.test/x"))
        os.environ.pop("DISPLAY")
        self.assertFalse(self.plat.open_url("https://example.test/x"))
        # 没有 xdg-open：不报错；绝不打印网址（面板网址带口令）
        os.environ["PATH"] = str(self.tmp / "emptybin")
        (self.tmp / "emptybin").mkdir()
        out = StringIO()
        with redirect_stdout(out):
            ok = self.plat.open_url("https://example.test/no-opener")
        self.assertFalse(ok)
        self.assertEqual(out.getvalue(), "")
        h = self.hub()
        base = h.projects.ROOT if h.MULTI else h.HOME
        self.assertTrue(str(base.resolve()).startswith(str(self.tmp.resolve())), base)
        base.mkdir(parents=True, exist_ok=True)
        (base / ".ui_token").write_text("fake-token")
        os.environ["HUB_AGENT"] = "w"
        out = StringIO()
        with redirect_stdout(out):
            h.cmd_web([])
        self.assertIn("没能自动打开浏览器", out.getvalue())
        self.assertIn(".ui_token", out.getvalue())
        self.assertNotIn("fake-token", out.getvalue())

    def test_linux_notify_send_and_missing_silent_doctor_note(self):
        self.platform("linux")
        log = self.tmp / "notify.args"
        self.putbin("notify-send", "#!/bin/sh\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done >> \"$FAKE_NOTIFY_ARGS\"\n")
        os.environ["FAKE_NOTIFY_ARGS"] = str(log)
        self.assertTrue(self.plat.notify_send("测试通知正文"))
        args = log.read_text().splitlines()
        self.assertIn("测试通知正文", args)
        os.environ["PATH"] = str(self.tmp / "emptybin")
        (self.tmp / "emptybin").mkdir(exist_ok=True)
        self.assertFalse(self.plat.notify_send("没有命令时静默"))
        self.assertFalse(self.plat.notify_available())
        h = self.hub()
        self.assertTrue(any("notify-send" in x for x in h.doctor_findings()), h.doctor_findings())

    def test_casefold_only_on_mac_or_mnt_drive(self):
        self.platform("darwin")
        self.assertTrue(self.plat.same_ci("/tmp/Foo", "/tmp/foo"))
        self.platform("linux")
        self.assertFalse(self.plat.same_ci("/tmp/Foo", "/tmp/foo"))
        self.assertTrue(self.plat.same_ci("/mnt/c/Users/Foo", "/mnt/c/users/foo"))
        h = self.hub()
        u = self.ui()
        self.assertFalse(h._same_ci("/tmp/Foo", "/tmp/foo"))
        self.assertFalse(u._same_ci("/tmp/Foo", "/tmp/foo"))

    def test_linux_system_dirs_and_ps_commands(self):
        self.platform("linux")
        dirs = self.plat.system_dirs()
        for d in ("/proc", "/sys", "/dev", "/boot", "/root", "/lib"):
            self.assertIn(d, dirs)
        self.assertNotIn("/run", dirs)
        self.assertNotIn("/mnt", dirs)
        self.assertTrue(self.plat.in_system_dirs("/proc/1"))
        self.assertFalse(self.plat.in_system_dirs("/run/user/1"))
        self.assertFalse(self.plat.in_system_dirs("/mnt/c/work"))
        self.platform("darwin")
        self.assertNotIn("/proc", self.plat.system_dirs())

    def test_ps_uses_ww_A_and_mac_real_matches_old(self):
        calls = []

        def fake_run(args, **k):
            calls.append(list(args))
            if "pid=,ppid=,command=" in args:
                return subprocess.CompletedProcess(
                    args, 0, f"{os.getpid()} 1 python3 claude definitely-not-any-claude-sid\n", "")
            if "pid=,command=" in args:
                return subprocess.CompletedProcess(
                    args, 0, f"{os.getpid()} python3 claude definitely-not-any-claude-sid\n", "")
            if "command=" in args:
                return subprocess.CompletedProcess(
                    args, 0, "python3 claude definitely-not-any-claude-sid\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")

        old_run = subprocess.run
        subprocess.run = fake_run
        self.addCleanup(setattr, subprocess, "run", old_run)
        h = self.hub()
        u = self.ui()
        self.assertTrue(h._sid_in_use("definitely-not-any-claude-sid"))
        self.assertIn(str(os.getpid()), h._process_table())
        self.assertTrue(any("pid=,ppid=,command=" in c for c in calls))
        self.assertTrue(all(c[:4] == ["ps", "-ww", "-A", "-o"] for c in calls if c and c[0] == "ps"))
        u._begin_request_cache()
        u._batch_pane_cmdlines({"w": os.getpid()})
        ps_calls = [c for c in calls if c and c[0] == "ps" and "pid=,command=" in c]
        self.assertTrue(ps_calls and ps_calls[-1][:5] == ["ps", "-ww", "-A", "-o", "pid=,command="])
        subprocess.run = old_run
        # 真命令：只看自己起的进程（别的程序随时在变），命令行很长也要完整，和旧写法一样
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "x" * 600 + "end-mark"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)

        def line(*args):
            for _ in range(50):
                out = subprocess.run(["ps", *args, "pid=,command="], capture_output=True, text=True).stdout
                got = [x.strip() for x in out.splitlines() if x.split()[:1] == [str(child.pid)]]
                if got and got[0].endswith("end-mark"):
                    return got
                time.sleep(0.05)
            return got

        new = line("-ww", "-A", "-o")
        self.assertTrue(new and new[0].endswith("x" * 600 + "end-mark"), new)
        if sys.platform == "darwin":
            self.assertEqual(new, line("-axo"))

    def test_claude_tmpdir_allowed(self):
        self.platform("linux")
        h = self.hub()
        h.HOME.mkdir(parents=True, exist_ok=True)
        h.save(h.AGENTS, {"boss": "w", "agents": {"w": {"kind": "claude", "model": "x", "cwd": str(self.tmp)}}})
        p = Path(tempfile.gettempdir()) / f"claude-{os.getuid()}" / "x.txt"
        text = f"Would you like to proceed?\n  $ touch {p}\n ❯ 1. Yes\n   2. No"
        sug = h.approve_suggestion("w", text=text)
        self.assertEqual(sug["action"], "allow", sug)


class RulesEnvFileTest(PlatBase):
    def test_secret_tool_and_keyring_rules_in_three_places(self):
        h = self.hub()
        cmd = "secret-tool lookup service agenthub account deepseek"
        self.assertTrue(h.CRED_CMD.search(cmd))
        self.assertTrue(h.CRED_CMD.search("cat ~/.local/share/keyrings/login.keyring"))
        text = f"Would you like to proceed?\n  $ {cmd}\n ❯ 1. Yes\n   2. No"
        sug = h.approve_suggestion("w", text=text) if (self.tmp / "agents.json").exists() else None
        # 配置助手拒绝规则
        h.HOME.mkdir(parents=True, exist_ok=True)
        h.save(h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "helper": {"kind": "claude", "cwd": str(self.tmp), "helper": True}}})
        deny = "\n".join(json.loads(h.write_hook_settings("helper").read_text())["permissions"]["deny"])
        for token in ("secret-tool", "keyrings"):
            self.assertIn(token, deny)
        sug = h.approve_suggestion("boss", text=text)
        self.assertEqual(sug["action"], "deny", sug)
        # hubconfig 默认 deny_patterns 也覆盖
        hc = util.load_module(util.ROOT / "hubconfig.py", dict(os.environ))
        pats = hc.defaults()["approve_rules"]["deny_patterns"]
        self.assertTrue(any(re.search(p, cmd, re.I) for p in pats))
        self.assertTrue(any(re.search(p, "cat ~/.local/share/keyrings/x", re.I) for p in pats))

    def test_env_file_linux_xdg_runtime_perms_delete_cleanup_fallback_rules(self):
        self.platform("linux")
        run = self.tmp / "run"
        run.mkdir(mode=0o700)
        os.environ["XDG_RUNTIME_DIR"] = str(run)
        h = self.hub()
        h.HOME.mkdir(parents=True, exist_ok=True)
        self.h_save(h, {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(self.tmp)}}})
        prov = {"id": "deepseek", "needs_key": True, "key_env": "ANTHROPIC_AUTH_TOKEN"}
        old_fchmod = os.fchmod
        os.fchmod = lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应先创建再 chmod"))
        try:
            path = h.write_env_file(prov, "sk-fake-env")
        finally:
            os.fchmod = old_fchmod
        self.assertEqual(path.parent.parent.resolve(), run.resolve())
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        # build_launch 的命令读完就删
        old_key = h.keychain_get
        h.keychain_get = lambda pid: "sk-fake-env"
        self.addCleanup(setattr, h, "keychain_get", old_key)
        cmd = h.build_launch("w", {"kind": "claude", "provider": "deepseek", "model": "x", "cwd": str(self.tmp)})
        self.assertIn(". ", cmd)
        self.assertIn("rm -f", cmd)
        # 连着启动几个会话：后一个不能删掉前一个还没读的 env 文件，不然前一个拿不到 Key
        self.assertTrue(path.exists())
        self.assertEqual(len(list(path.parent.glob("env-*.sh"))), 2)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        # 残留清理：只清自己安装目录里的 env-*.sh，不动别的安装/别人的文件
        own_dir = path.parent
        old = own_dir / "env-old.sh"; old.write_text("export X=1\n")
        other = own_dir / "keep.txt"; other.write_text("keep")
        os.utime(old, (0, 0))
        os.utime(path, (0, 0))
        other_install = run / "agenthub-other"
        other_install.mkdir(mode=0o700)
        other_file = other_install / "env-old.sh"; other_file.write_text("someone else")
        os.utime(other_file, (0, 0))
        h._cleanup_env_files(max_age=60)
        self.assertFalse(old.exists())
        self.assertFalse(path.exists())
        self.assertTrue(other.exists())
        self.assertTrue(other_file.exists())
        fresh = own_dir / "env-fresh.sh"; fresh.write_text("export X=1\n")
        h._cleanup_env_files()
        self.assertTrue(fresh.exists())
        # 没有 XDG_RUNTIME_DIR / 不是目录 / 不属于当前用户时退回 HOME/state
        os.environ.pop("XDG_RUNTIME_DIR", None)
        fallback = h.write_env_file(prov, "sk-fake-env")
        self.assertEqual(fallback.parent.resolve(), (h.HOME / "state").resolve())
        os.environ["XDG_RUNTIME_DIR"] = str(run)
        old_uid = os.getuid
        os.getuid = lambda: old_uid() + 1
        try:
            self.assertIsNone(self.plat.env_file_dir("install", create=False))
        finally:
            os.getuid = old_uid
        # 拦截规则覆盖新位置
        os.environ["XDG_RUNTIME_DIR"] = str(run)
        deny = "\n".join(json.loads(h.write_hook_settings("w").read_text())["permissions"]["deny"])
        self.assertIn(str(own_dir.parent / "agenthub-*"), deny)
        self.assertIn("env-*.sh", deny)

    @staticmethod
    def h_save(h, data):
        h.save(h.AGENTS, data)


if __name__ == "__main__":
    unittest.main()
