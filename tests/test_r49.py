import json
import os
import tempfile
import unittest
from pathlib import Path

import util


def run(m, *argv):
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


def hook(env, tool, **inp):
    import subprocess
    import sys
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp}
    r = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


class HelperEscalationTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.root = Path(env["AGENTHUB_ROOT"])
        (self.root / "providers.json").write_text("{}")
        (self.root / "HUB.md").write_text("doc")
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "myhelper", "agents": {
                "myhelper": {"kind": "claude", "helper": True, "cwd": str(self.tmp)},
                "boss": {"kind": "claude"}}}))
        self.env = dict(os.environ, HUB_HOME=str(self.tmp), HUB_AGENT="myhelper",
                        HUB_HELPER="1", AGENTHUB_ROOT=str(self.root))
        self._saved = {k: os.environ.get(k) for k in ("HUB_HELPER", "HUB_AGENT")}
        for k, v in self.env.items():
            os.environ[k] = str(v)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        util.safe_rmtree(self.tmp)

    def test_helper_cannot_change_own_config(self):
        h = util.load_hub(self.env)
        for argv in (["role", "myhelper", "普通成员"], ["add", "evil", "claude"],
                     ["rm", "boss"], ["rename", "myhelper", "x"], ["model", "myhelper"],
                     ["config", "set", "watchdog", "false"], ["boss", "boss"]):
            with self.assertRaises(SystemExit, msg=argv):
                run(h, *argv)
        self.assertTrue(h.reg()["agents"]["myhelper"]["helper"])

    def test_helper_whitelist_is_precise(self):
        for cmd in ("hub role myhelper 普通成员", "hub add evil --boss",
                    "hub provider set-key deepseek", "hub provider key-submit x --stdin",
                    "hub model myhelper", "hub project archive hq", "hub rm boss",
                    "hub rename boss evil", "hub -p hq approve boss"):
            out = hook(self.env, "Bash", command=cmd)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
        for cmd in ("hub provider ls", "hub provider test deepseek",
                    "hub provider request-key deepseek", "hub task ls", "hub send boss hi"):
            self.assertIsNone(hook(self.env, "Bash", command=cmd), cmd)

    def test_read_realpath_symlink_hardlink_and_grep(self):
        secret = self.tmp / ".claude" / ".credentials.json"
        secret.parent.mkdir(parents=True)
        secret.write_text("SECRET")
        link = self.root / "notes.md"
        link.symlink_to(secret)
        hard = self.root / "notes2.md"
        os.link(secret, hard)
        for p in (str(link), str(hard), str(secret), str(self.root / ".." / "x")):
            out = hook(self.env, "Read", file_path=p)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", p)
        for tool in ("Grep", "Glob"):
            out = hook(self.env, tool, path=str(self.root / ".ui_token"), pattern=".")
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny", tool)
        self.assertIsNone(hook(self.env, "Read", file_path=str(self.root / "providers.json")))

    def test_helper_settings_deny_grep_and_empty_sources(self):
        h = util.load_hub(self.env)
        p = h.write_hook_settings("myhelper")
        d = json.loads(p.read_text())
        self.assertIn("Grep", d["permissions"]["deny"])
        self.assertIn("Glob", d["permissions"]["deny"])
        self.assertNotIn("Bash(hub role:*)", d["permissions"]["allow"])
        cmd = h.start_cmd("myhelper", h.reg()["agents"]["myhelper"])
        self.assertIn('--setting-sources ""', cmd)
        ui = (util.ROOT / "ui.py").read_text()
        self.assertIn('helper-cwd', ui)


class NormalBypassTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        (self.tmp / "projects.json").write_text(json.dumps(
            {"projects": {"p1": {"workdir": str(self.tmp), "status": "active"}}}))
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))
        run(self.h, "add", "boss", "claude", "--model", "x", "--cwd", str(self.tmp))
        with self.h.locked():
            r = self.h.reg(); r["boss"] = "boss"; self.h.save(self.h.AGENTS, r)
        self.env = dict(os.environ, HUB_HOME=str(self.tmp), HUB_AGENT="w",
                        AGENTHUB_ROOT=str(self.tmp), HUB_PROJECT="p1")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_normal_guard_parses_project_option_and_compound(self):
        def dec(cmd):
            out = hook(self.env, "Bash", command=cmd)
            return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")
        for cmd in ("hub -p p1 approve w", "hub --project=p1 config set approve_on_behalf false",
                    "hub -p p1 project archive p1", "hub -p p1 rm w"):
            self.assertEqual(dec(cmd), "ask", cmd)
        self.assertIsNone(dec("hub --project=p1 config set watchdog false"))
        self.assertIn(dec('hub task add "$(cat /etc/passwd)"'), (None, "ask"))
        self.assertIsNone(dec("hub task ls"))
        self.assertIsNone(dec("hub task ls -a; echo ----; hub inbox; echo ----; hub ls"))
        self.assertIsNone(dec("hub ls && cat /etc/passwd"))
        self.assertEqual(dec("echo x; hub rm y"), "ask")
        self.assertIsNone(dec('hub task add "foo; bar"'))
        self.assertEqual(dec("echo x; hub -p p1 approve w"), "ask")
        self.assertIsNone(dec("hub task ls > /tmp/x"))
        self.assertIsNone(dec("hub task add `cat /etc/passwd`"))
        self.assertIsNone(dec("hub task add 'unclosed"))

    def test_boss_approve_deny_allowed_nonboss_and_force_ask(self):
        boss_env = dict(self.env, HUB_AGENT="boss")
        for cmd in ("hub approve w", "hub deny w reason"):
            out = hook(boss_env, "Bash", command=cmd)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow", cmd)
        for cmd in ("hub approve w", "hub approve w --force", "hub approve w; hub task ls"):
            out = hook(self.env, "Bash", command=cmd)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask", cmd)
        out = hook(boss_env, "Bash", command="hub approve w --force")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_gem60_boss_and_wrapper_bypasses_ask(self):
        boss_env = dict(self.env, HUB_AGENT="boss")
        bad = [
            "hub approve coder $'\\'' && echo ran_extra # '",
            "hub approve coder $\\\n(echo ok)",
            "hub approve coder > \"/dev/null\" && echo x > /tmp/x",
            "hub approve coder >&1marker.txt",
            "hub approve coder --extra",
            "/tmp/fake/hub approve coder",
            "hub -p p1 approve coder",
        ]
        for cmd in bad:
            out = hook(boss_env, "Bash", command=cmd)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "ask", cmd)
        for cmd in ("hub approve coder", "hub deny coder reason"):
            out = hook(boss_env, "Bash", command=cmd)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow", cmd)

    def test_global_project_option_and_compound(self):
        self.h._capture = lambda n, h=0: "Proceed?\n❯ 1. Yes\n  2. No"
        for txt in ('cp x ".."', "cp x ..; ls", "cp x '..'", "cp x ..&"):
            self.assertEqual(self.h.approve_suggestion("w", text=txt)["action"], "ask_user", txt)

    def test_shortcode_uses_last_matching(self):
        # 低-1：前置伪造 #deadbe 不应阻止末尾真实短码纠偏
        src = (util.ROOT / "ui.py").read_text()
        self.assertIn("for code in reversed(codes)", src)


if __name__ == "__main__":
    unittest.main()
