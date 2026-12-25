import contextlib
import fcntl
import io
import json
import os
import subprocess
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class DetectAndRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_backup_dir_default_uses_test_env(self):
        bdir, tdir = str(self.tmp / "backup"), str(self.tmp / "tmp")
        old = (os.environ.get("HUB_BACKUP_DIR"), os.environ.get("HUB_TMP_DIR"))
        os.environ["HUB_BACKUP_DIR"], os.environ["HUB_TMP_DIR"] = bdir, tdir
        try:
            cfg = util.load_module(util.ROOT / "hubconfig.py")
            self.assertEqual(cfg.defaults()["backup_dir"], bdir)
            self.assertEqual(cfg.defaults()["tmp_dir"], tdir)
        finally:
            for k, v in (("HUB_BACKUP_DIR", old[0]), ("HUB_TMP_DIR", old[1])):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_detect_connections_has_key_for_api(self):
        self.h.load_providers = lambda: {"deepseek": {"name": "DeepSeek", "needs_key": True,
                                                      "default_model": "x"}}
        d = self.h.detect_connections(which=lambda c: None, http_ok=lambda *a, **k: False,
                                      key_get=lambda pid: True, home=self.tmp)
        api = next(i for i in d["items"] if i["id"] == "deepseek")
        self.assertTrue(api["has_key"])
        self.assertTrue(api["available"])
        self.assertFalse(next(i for i in d["items"] if i["id"] == "claude")["has_key"])

    def test_paths_with_spaces_quoted_and_cwd_prefix(self):
        text = '产出 /Users/q/My Dir/hello.txt 完成，另见 "/Users/q/My Dir/a b.md"'
        got = self.h._paths_in(text, ["/Users/q/My Dir"])
        self.assertIn("/Users/q/My Dir/hello.txt", got)
        self.assertIn("/Users/q/My Dir/a b.md", got)

    def test_credential_command_never_allow_even_redirected_to_tmp(self):
        self.h._capture = lambda name, history=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No"
        for txt in ("security find-generic-password -s agenthub -a deepseek -w > " + str(self.tmp / "x"),
                    "cat ~/.claude/.credentials.json > " + str(self.tmp / "x"),
                    "env | grep ANTHROPIC_AUTH_TOKEN"):
            r = self.h.approve_suggestion("w", text=txt)
            self.assertEqual(r["action"], "deny", (txt, r))

    def test_workdir_spaced_path_can_allow(self):
        self.h._capture = lambda name, history=0: "Apply edit?\n❯ 1. Yes\n  2. No"
        inner = self.tmp / "a b.txt"
        r = self.h.approve_suggestion("w", text="写 " + str(inner))
        self.assertNotEqual(r["action"], "deny")
        # 重定向本身不涉及凭据，仍按路径规则判断
        r2 = self.h.approve_suggestion("w", text="cat " + str(inner) + " > " + str(self.tmp / "out.txt"))
        self.assertNotEqual(r2["action"], "deny")

    def test_pure_yes_accepts_trust_but_not_wider(self):
        self.assertTrue(self.h._pure_yes("❯ 1. Trust this folder"))
        self.assertTrue(self.h._pure_yes("Yes, proceed"))
        self.assertFalse(self.h._pure_yes("Always trust this folder"))
        self.assertFalse(self.h._pure_yes("2. No"))


class UiSensitiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        cwd = self.tmp / "work"
        cwd.mkdir()
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(cwd)}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.cwd = cwd

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_file_api_rejects_ui_token_env_and_credentials(self):
        for name, text in ((".ui_token", "tok"), ("state/env-x.sh", "export K=1"),
                           (".credentials.json", "{}")):
            p = self.tmp / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            r = self.ui.read_file(str(p), agent="w")
            self.assertIn("error", r, name)
        ok = self.cwd / "ok.txt"
        ok.write_text("hi")
        self.assertEqual(self.ui.read_file(str(ok), agent="w")["text"], "hi")

    def test_key_pending_matches_exact_nonce(self):
        # 低-3：子串匹配已改为 JSON 精确比较
        src = (util.ROOT / "ui.py").read_text()
        self.assertIn("pending.get(\"nonce\") == nonce", src)


class HookSettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        with self.h.locked():
            r = self.h.reg()
            r["agents"]["setup-helper"] = {"kind": "claude", "provider": "claude", "model": "x",
                                            "cwd": str(self.tmp), "role": "配置助手", "helper": True}
            r["agents"]["w"] = {"kind": "claude", "provider": "claude", "model": "x",
                                 "cwd": str(self.tmp), "role": ""}
            self.h.save(self.h.AGENTS, r)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_helper_settings_deny_credentials(self):
        p = self.h.write_hook_settings("setup-helper")
        d = json.loads(p.read_text())
        deny = "\n".join(d["permissions"]["deny"])
        for token in ("Bash(security:*)", "Bash(/usr/bin/security:*)", "find-generic-password",
                      ".ui_token", "env-*.sh"):
            self.assertIn(token, deny)
        self.assertEqual(d["permissions"]["defaultMode"], "dontAsk")
        allow = "\n".join(d["permissions"]["allow"])
        self.assertIn("Bash(hub provider request-key:*)", allow)
        self.assertIn("Read(", allow)
        self.assertNotIn("Bash(hub:*)", allow)
        self.assertNotIn("Bash(hub approve:*)", allow)

    def test_auto_accept_only_workdir_and_can_be_disabled(self):
        wd = self.tmp / "proj dir"
        wd.mkdir()
        self.h.MULTI = True
        self.h.PROJECT = "p1"
        self.h.projects.get = lambda n: {"workdir": str(wd)}
        d = json.loads(self.h.write_hook_settings("w").read_text())
        allow = d["permissions"]["allow"]
        abs_wd = "/" + str(wd.resolve())
        self.assertIn(f"Edit({abs_wd}/**)", allow)
        self.assertIn(f"Write({abs_wd}/**)", allow)
        self.assertIn("Bash(hub task:*)", allow)
        self.assertIn("Bash(hub send:*)", allow)
        for bad in ("Bash(hub:*)", "Bash(hub approve:*)", "Bash(hub config:*)",
                    "Bash(hub rm:*)", "Bash(hub provider:*)", "Bash(hub project archive:*)",
                    "Bash(hub add:*)", "Bash(hub role:*)", "Bash(hub model:*)", "Bash(hub detect:*)"):
            self.assertNotIn(bad, allow)
        self.assertIn("Bash(hub project show:*)", allow)
        att_allow = f"Read(/{Path(self.h.hubconfig.tmp_dir()).resolve() / 'attachments'}/**)"
        self.assertIn(att_allow, allow)
        self.assertFalse(any(a.startswith("Edit(") and str(wd) not in a for a in allow))
        self.h.hubconfig.load = lambda: {"auto_accept_workdir": False}
        d2 = json.loads(self.h.write_hook_settings("w").read_text())
        att_allow2 = f"Read(/{Path(self.h.hubconfig.tmp_dir()).resolve() / 'attachments'}/**)"
        self.assertEqual(d2.get("permissions", {}).get("allow"), [att_allow2])
        self.assertIn(".ui_token", "\n".join(d2["permissions"]["deny"]))

    def test_pretool_guard_blocks_helper_security(self):
        env = dict(os.environ, HUB_AGENT="setup-helper", HUB_HOME=str(self.tmp))
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "tool_input": {"command": "security find-generic-password -s agenthub -a deepseek -w"}}
        r = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        payload["tool_input"]["command"] = "hub task ls"
        r2 = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                            capture_output=True, text=True, env=env)
        self.assertEqual(r2.stdout.strip(), "")


class InstallPortTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.root = self.tmp / "install"
        self.la = self.tmp / "launch"

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    @unittest.skipUnless(util.IS_DARWIN, "launchd 安装选项仅 macOS")
    def test_no_launchd_writes_no_plist_and_persists_port(self):
        env = dict(os.environ)
        env.pop("HUB_UI_PORT", None)  # 外部 HUB_UI_PORT 不能污染本用例（低-1）
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", str(self.root),
                            "--bin-dir", str(self.tmp / "bin"), "--launchd-dir", str(self.la),
                            "--no-launchd"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.la.exists(), list(self.la.iterdir()) if self.la.exists() else "")
        port = int((self.root / ".ui_port").read_text().strip())
        self.assertGreater(port, 0)
        henv = dict(os.environ, AGENTHUB_ROOT=str(self.root), HUB_HOME=None, HUB_PROJECT=None)
        henv.pop("HUB_UI_PORT", None)
        h = util.load_module(util.ROOT / "hub", henv)
        self.assertEqual(h.ui_port(), port)
        self.assertIn(f"127.0.0.1:{port}", h.panel_url("t"))


class WatchdogGuardTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        os.environ["HUB_WATCHDOG"] = "1"
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg()
                r["agents"]["boss"].pop("stopped", None)
                r["agents"]["boss"].pop("default_paused", None)
                self.h.save(self.h.AGENTS, r)
        run(self.h, "project", "new", "fresh")
        with self.h.use_project("fresh"):
            self.h.save(self.h.TASKS, {"next": 2, "items": [
                {"id": 1, "title": "T", "owner": "boss", "status": "进行中", "notes": []}]})
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.inbox = {}
        self.h.deliver = lambda to, msg, sender=None: self.h.inbox_append(
            to, sender or self.h.current_sender(), msg)
        self.h.cmd_up = lambda args: None
        self.h.hubconfig.save(dict(self.h.hubconfig.load(), watchdog=True, report_silence_min=1))

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_new_project_not_treated_as_silent_for_60_min(self):
        now = time.time()
        self.h._watchdog_tick(now=now)
        texts = "\n".join(e["text"] for e in self.h.inbox_read("boss"))
        self.assertNotIn("fresh", texts)
        self.h._watchdog_tick(now=now + 120)
        texts = "\n".join(e["text"] for e in self.h.inbox_read("boss"))
        self.assertIn("fresh", texts)

    def test_tick_lock_skips_when_another_tick_running(self):
        sd = self.h.HOME / "state"
        sd.mkdir(parents=True, exist_ok=True)
        f = open(sd / ".watchdog.lock", "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.h.watchdog_tick(now=time.time()), [])
        finally:
            f.close()


if __name__ == "__main__":
    unittest.main()
