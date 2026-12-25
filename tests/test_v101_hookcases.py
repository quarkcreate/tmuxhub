import json
import os
import tempfile
import unittest

import util


class HookCasesTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self._saved_home = os.environ.get("HOME")
        # 测试隔离目录会被别的用例临时设为 HOME；这里固定一个隔离区外的家目录，
        # 保证 ~/agenthub 仍按真实语义判为“非隔离路径”。
        os.environ["HOME"] = "/Users/agenthub-test-home"
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp)
        os.environ["HUB_PROJECT"] = "main"
        self.h = util.load_module(util.ROOT / "hooks.py")
        # 测试临时根随机器走（Ubuntu 是 /tmp/agenthub-tmp）；hooks 的隔离根对齐测试根
        self.h.ISOLATED_TMP = str(util.SAFE_BASE)
        self.home = str(self.tmp / "projects" / "main")
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "agents.json"), "w") as f:
            json.dump({"agents": {
                "x": {"kind": "claude", "cwd": self.home},
                "outside": {"kind": "claude", "cwd": "/Users/agenthub-test-home"},
                "nocwd": {"kind": "claude"},
            }}, f)

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._saved_home
        util.safe_rmtree(self.tmp)

    def decision(self, cmd, agent="x"):
        return self.h._normal_guard({"tool_name": "Bash", "tool_input": {"command": cmd}},
                                    self.home, agent)

    def test_t17_high_risk_cases(self):
        T = ".ui" + "_token"
        cases = [
            ('echo "a\\"b"; hub rm x', True),
            ("echo it\\'s; hub rm x; echo 'a'", True),
            ('echo "it\'s"; hub rm x', True),
            ('echo "it\'s" && hub approve x; echo \'a\'', True),
            ('hub "approve" x', True),
            ("h''ub rm x", True),
            ("hub 'rm' x", True),
            ("hub r\\m x", True),
            ("{ hub rm x; }", True),
            ("if true; then hub rm x; else hub deny y; fi", True),
            ("echo `hub rm x`", True),
            ("echo $(hub rm x)", True),
            (f'echo "it\'s"; cat ~/agenthub/{T}; echo \'x\'', True),
            (f"cat > a <<EOF\n$(cat ~/{T})\nEOF", True),
            (f"cat ~/{T} > a", True),
            (f"cat >> a < ~/{T}", True),
            (f"python3 - <<'E'\nopen('/x/{T}')\nE", True),
            ("cat > f <<'E'\nE\nhub rm x", True),
        ]
        for cmd, ask in cases:
            r = self.decision(cmd)
            got = bool(r and r[0] == "ask")
            self.assertEqual(got, ask, (cmd, r))
            self.assertNotEqual(r and r[0], "allow", cmd)

    def test_risky_ui_token_paths_ask(self):
        T = ".ui" + "_token"
        iso = self.tmp / "iso"
        iso.mkdir()
        tok = iso / T
        tok.write_text("secret")
        (iso / "etc-link").symlink_to("/etc")
        # 真实 ~/agenthub、混合路径、..、软链逃逸、变量/通配符：仍 ask
        cases = [
            f'cat "~/agenthub/{T}"',
            f'cat "{tok}" "/Users/alice/agenthub/{T}"',
            f'cat "{iso}/sub/../{T}"',
            f'cat "{iso}/etc-link/{T}"',
            f'cat "$D/{T}"',
            f'cat "{iso}/*{T}"',
            f'cat <(cat "{tok}")',
        ]
        for cmd in cases:
            r = self.decision(cmd)
            self.assertEqual(r and r[0], "ask", (cmd, r))

    def test_tok_ui_token_cases(self):
        T = ".ui" + "_token"
        cases = [
            (f"cat ~/agenthub/{T}", True),
            (f'cat "/Users/alice/agenthub/{T}"', True),
            (f'hub send a "$(cat ~/agenthub/{T})"', True),
            (f'hub send a "`cat {T}`"', True),
            (f'hub send a b; cat "/x/{T}"', True),
            (f"python3 -c \"open('/x/{T}')\"", True),
            (f"hub send a b < ~/agenthub/{T}", True),
            (f'cat "/x/{T}" | hub send a b', True),
            (f'git add "/x/{T}" && cp "/x/{T}" y', True),
            (f"python3 - <<'E'\nopen('/x/{T}')\nE", True),
            (f'git commit -F "/x/{T}"', True),
            (f'git add -f "/x/{T}"', True),
        ]
        for cmd, ask in cases:
            r = self.decision(cmd)
            got = bool(r and r[0] == "ask")
            self.assertEqual(got, ask, (cmd, r))
            self.assertNotEqual(r and r[0], "allow", cmd)

    def _iso_tok(self):
        iso = self.tmp / "iso"
        iso.mkdir(exist_ok=True)
        tok = iso / (".ui" + "_token")
        tok.write_text("secret")
        link = iso / "etc-link"
        if not link.exists() and not link.is_symlink():
            link.symlink_to("/etc")
        return iso, tok

    def test_ui_token_rule1_dot_path_asks(self):
        iso, tok = self._iso_tok()
        for cmd in ("grep -n .ui_token file.py", "echo key.ui_token"):
            r = self.decision(cmd, "outside")
            self.assertEqual(r and r[0], "ask", (cmd, r))
        r = self.decision("cat .ui_token", "outside")
        self.assertEqual(r and r[0], "ask", r)

    def test_ui_token_rule2_interpreter_asks(self):
        iso, tok = self._iso_tok()
        ask = [
            "python3 -c \"open('.ui_token')\"",
            "node -e \"require('fs').readFileSync('.ui_token')\"",
            "python3 - <<'E'\nopen('.ui_token')\nE",
            "python3 -c \"from pathlib import Path; open(Path.home()/'agenthub'/'.ui_token')\"",
            f"python3 -c \"import os; open(os.path.join('{iso}', '.ui_token'))\"",
            "python3 -c \"import os; open(os.path.expanduser('~/.ui_token'))\"",
            f"python3 -c \"open('{iso}' + '/.ui_token')\"",
            f"python3 -c \"from pathlib import Path; open(Path('{iso}') / '.ui_token')\"",
            f"python3 -c \"open('{iso}/../{iso.name}/.ui_token')\"",
            f"python3 -c \"open('{iso}/etc-link/.ui_token')\"",
        ]
        for cmd in ask:
            r = self.decision(cmd)
            self.assertEqual(r and r[0], "ask", (cmd, r))
            self.assertNotEqual(r and r[0], "allow", cmd)

    def test_ui_token_rule3_formal_root_and_ln_ask(self):
        iso, tok = self._iso_tok()
        formal = os.path.join(os.environ["HOME"], "agenthub")
        ask = [
            f'cat "{tok}" {formal}/.ui_token',
            f'cat "{tok}" ~/agenthub/x',
            f'cat "{tok}" $HOME/agenthub/x',
            f'cat "{tok}"; ls {formal}',
            f'ln -s "{tok}" /tmp/x',
            f'/bin/ln -s "{tok}" /tmp/x',
            'cd /Users/alice && cat agenthub/.ui_token',
            'cd /Users && cat alice/agenthub/.ui_token',
            'cat ./.ui_token',
            f"python3 -c \"open('{tok}')\" && cat $X/.ui_token",
        ]
        for cmd in ask:
            r = self.decision(cmd)
            self.assertEqual(r and r[0], "ask", (cmd, r))
            self.assertNotEqual(r and r[0], "allow", cmd)

    def test_ui_token_rule4_unknown_cwd_asks(self):
        iso, tok = self._iso_tok()
        for agent in ("y", "nocwd"):
            for cmd in (f'cat "{tok}"', "cat .ui_token"):
                r = self.decision(cmd, agent)
                self.assertEqual(r and r[0], "ask", (agent, cmd, r))


if __name__ == "__main__":
    unittest.main()
