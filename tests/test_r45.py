import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


def hook(env, tool, **inp):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp}
    r = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


class HelperWhitelistTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "myhelper", "agents": {
                "myhelper": {"kind": "claude", "helper": True, "cwd": str(self.tmp)},
                "worker": {"kind": "claude", "cwd": str(self.tmp)}}}))
        self.env = dict(os.environ, HUB_HOME=str(self.tmp), HUB_AGENT="myhelper",
                        AGENTHUB_ROOT=str(self.tmp))

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def assert_deny(self, tool, **inp):
        out = hook(self.env, tool, **inp)
        self.assertIsNotNone(out, (tool, inp))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", (tool, inp))

    def test_helper_identity_from_agents_json_and_bypasses(self):
        for cmd in ("sh /tmp/r.sh", "echo c2VjdXJpdHk= | base64 -d | sh",
                    "python3 -c \"import subprocess; print('x')\"",
                    "se''curity find-generic-password -s agenthub -a x -w",
                    "/tmp/hub task ls", "hub approve boss"):
            self.assert_deny("Bash", command=cmd)
        self.assert_deny("Write", file_path=str(self.tmp / "r.sh"), content="x")
        self.assert_deny("Edit", file_path=str(self.tmp / "a"))
        (self.tmp / ".ui_token").write_text("secret")
        (self.tmp / ".env.local").write_text("K=v")
        self.assert_deny("Read", file_path=str(self.tmp / ".ui_token"))
        self.assert_deny("Read", file_path=str(self.tmp / ".env.local"))
        self.assert_deny("WebFetch", url="https://example.com")

    def test_helper_allows_single_safe_hub_command(self):
        for cmd in ("hub task ls", "hub provider request-key deepseek", "hub send boss hi",
                    "hub inbox"):
            self.assertIsNone(hook(self.env, "Bash", command=cmd), cmd)

    def test_user_level_bash_star_is_not_loaded_and_hook_still_denies(self):
        home = self.tmp / "home"
        (home / ".claude").mkdir(parents=True)
        (home / ".claude" / "settings.json").write_text(json.dumps(
            {"permissions": {"allow": ["Bash(*)"]}}))
        env = dict(self.env, HOME=str(home))
        # 启动参数排除 user settings；即使项目/本地有宽规则，PreToolUse 仍拒绝
        h = util.load_hub(env)
        with h.locked():
            r = h.reg(); r["agents"]["myhelper"]["helper"] = True; h.save(h.AGENTS, r)
        cmd = h.start_cmd("myhelper", r["agents"]["myhelper"])
        self.assertIn("--permission-mode dontAsk", cmd)
        self.assertIn('--setting-sources ""', cmd)
        self.assert_deny("Bash", command="cat ~/.claude/settings.json")

    def test_helper_settings_dontask_and_root_ui_token(self):
        root, env = util.isolated_root()
        try:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
            h = util.load_module(util.ROOT / "hub", env)
            h.ensure_hq()
            with h.use_project("hq"):
                with h.locked():
                    r = h.reg()
                    r["agents"]["setup-helper"] = {"kind": "claude", "provider": "claude",
                                                    "cwd": str(root), "helper": True}
                    h.save(h.AGENTS, r)
                p = h.write_hook_settings("setup-helper")
                d = json.loads(p.read_text())
                self.assertEqual(d["permissions"]["defaultMode"], "dontAsk")
                deny = "\n".join(d["permissions"]["deny"])
                root_abs = "//" + str(root).lstrip("/")
                self.assertIn(f"Read({root_abs}/.ui_token)", deny)
                self.assertNotIn(f"Read({root_abs}/projects/hq/.ui_token)", deny)
                cmd = h.start_cmd("setup-helper", r["agents"]["setup-helper"])
                self.assertIn("--permission-mode dontAsk", cmd)
                self.assertIn("--setting-sources """, cmd)
        finally:
            util.safe_rmtree(root)


class NormalGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.wd = self.tmp / "work"
        # 外接盘临时区内的写入按 1.0.1 新规不弹；越界测试目标放在工作区外、非临时区
        self.out = Path("/Users/alice/demo-app/agenthub-outside-test")
        self.wd.mkdir()
        (self.tmp / "projects.json").write_text(json.dumps(
            {"projects": {"p1": {"workdir": str(self.wd), "status": "active"}}}))
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "boss", "agents": {"boss": {"kind": "claude", "cwd": str(self.wd)},
                                        "w": {"kind": "claude", "cwd": str(self.wd)}}}))
        (self.wd / "link_out").symlink_to("/Users/alice/demo-app/docs/outside.patch")
        self.env = dict(os.environ, HUB_HOME=str(self.tmp), HUB_AGENT="w",
                        AGENTHUB_ROOT=str(self.tmp), HUB_PROJECT="p1")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def decision(self, tool, **inp):
        out = hook(self.env, tool, **inp)
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_edit_outside_and_symlink_escape_ask(self):
        self.assertEqual(self.decision("Edit", file_path=str(self.out / "secret.txt")), "ask")
        self.assertEqual(self.decision("Write", file_path="/Users/alice/demo-app/agenthub-outside-test/x"), "ask")
        self.assertEqual(self.decision("Edit", file_path=str(self.wd / "link_out")), "ask")
        self.assertIsNone(self.decision("Edit", file_path=str(self.wd / "ok.txt")))
        self.assertIsNone(self.decision("Edit", file_path="/tmp/scratch.txt"))
        self.assertIsNone(self.decision("Write", file_path="/tmp/a\\ b.txt"))

    def test_high_risk_hub_asks_but_common_commands_do_not(self):
        ask = [
            "hub approve w", "hub deny w x", "hub config set approve_on_behalf false",
            "hub config set auto_accept_workdir false",
            "hub rm x", "hub provider set-key deepseek", "hub project archive p1",
            "hub task ls; hub approve w", "hub -p p1 approve w",
            "hub --project=p1 config set approve_on_behalf false",
            "hub -p p1 project archive p1", "hub -p p1 rm w",
            "env hub approve w", "FOO=1 hub approve w", "(hub approve w)",
            "do hub deny w", "hub task ls\nhub approve w", "hub approve w \\\n",
        ]
        for cmd in ask:
            self.assertEqual(self.decision("Bash", command=cmd), "ask", cmd)
        no_ask = [
            "hub task ls",
            "hub config set watchdog false",
            "hub boss x",
            "hub task ls && cat /etc/passwd",
            "hub -p p1 ls",
            "cd /x && hub ls",
            "hub ls 2>&1",
            "hub task ls; hub inbox; echo ok",
            "hub task ls\nhub inbox",
            'hub task add "$(cat /etc/passwd)"',
            "hub task add 'a (b) * mul(a,b)'",
            'hub send reviewer "路径 ->"',
        ]
        for cmd in no_ask:
            self.assertIsNone(self.decision("Bash", command=cmd), cmd)
        for cmd in ("h''ub approve w", "\"h\"ub config set watchdog false",
                    "{ hub approve w; }"):
            self.assertNotEqual(self.decision("Bash", command=cmd), "allow", cmd)

    def test_real_readonly_replay_has_zero_prompts(self):
        replay = [
            "hub task ls -a; echo ----; hub inbox; echo ----; hub ls",
            "hub task ls\nhub inbox",
            "hub task add '修复 mul(a,b) 与 a*b 的备注'",
            'hub send reviewer "请检查括号 (a,b) 与星号 a*b"',
            "hub status --all",
            "hub project ls",
            "hub project show p1",
            "hub ls 2>&1",
            "cd ~/demo-app/agenthub && hub task ls",
        ]
        for cmd in replay:
            self.assertIsNone(self.decision("Bash", command=cmd), cmd)


class ApproveDotdotTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))
        self.h._capture = lambda n, h=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No"

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_dotdot_never_allow(self):
        for txt in (f"cp {self.tmp}/ok.txt ..", "cd .. && cat secret.txt",
                    f"cat {self.tmp}/../outside/secret"):
            r = self.h.approve_suggestion("w", text=txt)
            self.assertEqual(r["action"], "ask_user", (txt, r))

    def test_chinese_hint_not_treated_as_path(self):
        r = self.h.approve_suggestion("w", text="提示：/命令替换需人工确认")
        self.assertNotEqual(r["action"], "deny")
        self.assertNotIn("允许范围外", r.get("reason", ""))


class HumanApproveTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))
        cfg = self.h.hubconfig.load(); cfg["approve_on_behalf"] = False
        self.h.hubconfig.save(cfg)
        self.h._capture = lambda n, h=0: "Proceed?\n❯ 1. Yes\n  2. No"
        self.sent = []
        self.h.tmux = lambda *a, **k: self.sent.append(a) or type("R", (), {"returncode": 0, "stdout": ""})()

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_cli_human_removed_and_on_behalf_applies(self):
        for argv in (["approve", "w", "--force"], ["approve", "w", "--human", "--force"],
                     ["deny", "w", "x", "--human"]):
            with self.assertRaises(SystemExit, msg=argv):
                run(self.h, *argv)

    def test_panel_approve_in_ui_process(self):
        tmp, env = util.isolated_env()
        try:
            ui = util.load_module(util.ROOT / "ui.py", env)
            ui.screen = lambda n, h=0, fresh=False: "─" * 60 + "\n Bash command\n\n ls\n\nProceed?\n❯ 1. Yes\n  2. No"
            sent = []
            ui.tmux = lambda *a, **k: sent.append(a)
            out = ui._panel_approve("w")
            self.assertIn("已代为确认", out)
            self.assertTrue(any(x[-1] == "Enter" for x in sent))
        finally:
            util.safe_rmtree(tmp)

    def test_panel_approve_without_box_reports_refresh(self):
        tmp, env = util.isolated_env()
        try:
            ui = util.load_module(util.ROOT / "ui.py", env)
            ui.screen = lambda n, h=0, fresh=False: "Interrupted · What should Claude do instead?\n❯ \n"
            ui.tmux = lambda *a, **k: self.fail("no keys should be sent without a confirmation box")
            self.assertEqual(ui._panel_approve("w"), "屏幕上已没有确认框，状态已刷新")
        finally:
            util.safe_rmtree(tmp)


class SourceGuardTest(unittest.TestCase):
    def test_action_refreshes_state_after_no_box_approve_message(self):
        html = (util.ROOT / "ui.html").read_text()
        seg = html[html.index("async function act(d)"):html.index("async function handoff")]
        self.assertIn('if (HOME_VIEW) { refreshHome(); drawHqScreen(); } else { refresh(); }', seg)

    def test_ui_keyboard_enter_is_raw_and_drawer_blocked(self):
        html = (util.ROOT / "ui.html").read_text()
        seg = html[html.index("async function forwardAskKey"):html.index("async function hqSend")]
        self.assertIn('act: "key"', seg)
        self.assertNotIn('act: "approve"', seg)
        self.assertIn("#drawer.open", html)
        self.assertIn("askLabels(a.ask_text", html)

    def test_ui_env_clears_inherited_session_identity(self):
        tmp, env = util.isolated_env()
        try:
            ui = util.load_module(util.ROOT / "ui.py", dict(env, HUB_AGENT="boss", HUB_SESSION="x"))
            e = ui.hub_env()
            self.assertNotIn("HUB_AGENT", e)
            self.assertNotIn("HUB_SESSION", e)
        finally:
            util.safe_rmtree(tmp)

    def test_dead_ui_approve_removed(self):
        self.assertNotIn("def approve(name):", (util.ROOT / "ui.py").read_text())


class HelpZeroWriteTest(unittest.TestCase):
    def test_task_add_help_does_not_create_task(self):
        tmp, env = util.isolated_env()
        try:
            h = util.load_hub(env)
            out = run(h, "task", "add", "--help")
            self.assertIn("用法", out)
            self.assertFalse((Path(tmp) / "tasks.json").exists())
        finally:
            util.safe_rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
