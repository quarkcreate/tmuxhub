import json
import os
import subprocess
import unittest
from pathlib import Path

import util


def hook(env, tool, **inp):
    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp}
    r = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def decision(env, tool, **inp):
    out = hook(env, tool, **inp)
    return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")


class TokenExposureTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.root = Path(env["AGENTHUB_ROOT"])
        (self.root / ".ui_token").write_text("TOK")
        (self.root / "state").mkdir()
        (self.root / "state" / "env-x.sh").write_text("K=v")
        (self.root / "state" / "key_result.json").write_text("{}")
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "boss", "agents": {"boss": {"kind": "claude"}, "w": {"kind": "claude"}}}))
        self.env = dict(os.environ, HUB_HOME=str(self.tmp), HUB_AGENT="w",
                        AGENTHUB_ROOT=str(self.root))
        self.boss_env = dict(self.env, HUB_AGENT="boss")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_read_grep_glob_denied(self):
        for tool, inp in (
            ("Read", {"file_path": str(self.root / ".ui_token")}),
            ("Read", {"file_path": str(self.root / "state" / "env-x.sh")}),
            ("Read", {"file_path": str(self.root / "state" / "key_result.json")}),
            ("Grep", {"path": str(self.root), "pattern": "."}),
            ("Grep", {"path": str(self.root / ".ui_token"), "pattern": "."}),
            ("Glob", {"path": str(self.root), "pattern": "*"}),
        ):
            self.assertEqual(decision(self.env, tool, **inp), "deny", (tool, inp))

    def test_bash_ui_token_asks(self):
        self.assertEqual(decision(self.env, "Bash", command="cat /tmp/.ui_token"), "ask")
        self.assertEqual(decision(self.env, "Bash", command="hub task ls; cat .ui_token"), "ask")

    def test_unquoted_ui_token_asks(self):
        for cmd in ("cat .ui_token",
                    "hub send boss \"$(cat .ui_token)\"",
                    "hub task add 'x' | cat .ui_token",
                    "cat .ui_token > /tmp/x",
                    "hub task add 'x' < .ui_token",
                    "hub send boss `cat .ui_token`",
                    "git status .ui_token",
                    "hub send boss '.ui_token'; hub approve boss"):
            self.assertEqual(decision(self.env, "Bash", command=cmd), "ask", cmd)
            self.assertNotEqual(decision(self.env, "Bash", command=cmd), "allow", cmd)

    def test_all_sessions_permissions_deny_token_files(self):
        h = util.load_hub(self.env)
        d = json.loads(h.write_hook_settings("w").read_text())
        deny = "\n".join(d["permissions"]["deny"])
        for token in (".ui_token", "env-*.sh", "key_result.json"):
            self.assertIn(token, deny)

    def test_fake_hub_quote_and_boss_bad_name(self):
        self.assertNotEqual(decision(self.env, "Bash", command="h''ub approve boss"), "allow")
        self.assertNotEqual(decision(self.env, "Bash", command='"h"ub config set watchdog false'), "allow")
        for cmd in ("hub approve --force", "hub deny --force"):
            self.assertEqual(decision(self.boss_env, "Bash", command=cmd), "ask", cmd)


if __name__ == "__main__":
    unittest.main()
