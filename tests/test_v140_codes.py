"""1.4.0：结果用代号判断，不看文字；hooks.py 中英双语提示不许影响任何判断。"""
import ast
import json
import re
import sys
import threading
import unittest
import urllib.request

import util

SRC = (util.ROOT / "hooks.py").read_text()


def pairs():
    """hooks.py 里每一处 _bi(中文, 英文)。中文里的变量换成占位字。"""
    out = []
    for n in ast.walk(ast.parse(SRC)):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_bi":
            zh, en = n.args
            text = zh.value if isinstance(zh, ast.Constant) else "".join(
                v.value if isinstance(v, ast.Constant) else "甲" for v in zh.values)
            out.append((text, en.value))
    return out


class HookTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.h = util.load_hub(env)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {"w": {"kind": "claude", "cwd": str(self.tmp)}}})
        self.hooks = util.load_module(util.ROOT / "hooks.py")

    def test_every_reason_has_both_languages(self):
        self.assertGreaterEqual(len(pairs()), 30)
        for zh, en in pairs():
            self.assertRegex(zh, "[\u4e00-\u9fff]")
            self.assertNotRegex(en, "[\u4e00-\u9fff]")
            self.assertEqual(self.hooks._bi(zh, en), f"{zh} ({en})")
        # deny/ask/allow 的理由都走 _bi；名单文件那条先存进变量
        for line in re.findall(r'return "(?:deny|ask|allow)", (.+)', SRC):
            if re.search("[\u4e00-\u9fff]", line):
                self.assertTrue(line.startswith("_bi("), line)
        self.assertIn("why = _protect_local(", SRC)
        self.assertIn("reason = _bi(", SRC)

    def test_english_is_inert_for_the_rules(self):
        """确认框里会显示这些话，规则会读框里的文字：英文不能像路径，也不能碰上危险词。"""
        rules = self.h.hubconfig.load()["approve_rules"]["deny_patterns"]
        self.assertTrue(rules)
        for zh, en in pairs():
            self.assertNotRegex(en, r"[/~\\\"'`]|\.\.", en)
            self.assertEqual(self.h._paths_in(en), [], en)
            self.assertIsNone(self.h.CRED_CMD.search(en), en)
            self.assertNotIn("hooks.local", en.casefold())
            for p in rules:
                self.assertIsNone(re.search(p, en, re.I), (p, en))

    def test_same_suggestion_with_or_without_english(self):
        """同一个确认框，提示只有中文和中英都有，规则建议必须一样。"""
        t = self.tmp
        commands = {"allow": f"cat {t}/ok.txt", "deny": "cat /etc/hosts", "none": "make all", "dots": f"cp {t}/a ..",
                    "cred": "security find-generic-password", "push": "git push origin main",
                    "local": f"cat {t}/hooks.local.json"}
        seen = set()
        for cmd in commands.values():
            for zh, en in pairs():
                box = lambda why: (f" Bash command\n\n   {cmd}\n   Run it\n\n Hook PreToolUse:Bash requires confirmation:\n {why}\n\n"
                                   " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n")
                a = self.h.approve_suggestion("w", text=box(zh))
                b = self.h.approve_suggestion("w", text=box(self.hooks._bi(zh, en)))
                self.assertEqual((a["action"], a["reason"]), (b["action"], b["reason"]), (cmd, en))
                seen.add(a["action"])
        self.assertEqual(seen, {"allow", "deny", "ask_user"})

    def test_dialog_still_read_the_same(self):
        """英文让框里多一两行，标题、选项照样认得，按的还是只允许一次那项。"""
        hs = self.h.hubstate
        for zh, en in pairs():
            for why in (zh, self.hooks._bi(zh, en)):
                box = (f"{'─' * 80}\n Bash command\n\n   make all\n   Build\n\n Hook PreToolUse:Bash requires confirmation:\n {why}\n\n"
                       " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n Esc to cancel\n")
                self.assertEqual(hs.dialog_choice(box), "ok", why)
                self.assertTrue(hs.dialog_top_known(box), why)


class CodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.addCleanup(util.safe_rmtree, self.tmp)
        import os
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(env)
        self.ui = util.load_module(util.ROOT / "ui.py")
        self.hs = self.ui.hubstate

    def test_only_the_code_counts(self):
        M, ok = self.hs.Msg, self.hs.approved
        self.assertTrue(ok(M("已代为确认 w", "approved")))
        self.assertTrue(ok(M("Approved w", "approved")))
        self.assertFalse(ok("已代为确认 w"), "只有文字、没有代号，不算")
        for x in (M("已代为确认 w"), M("已拒绝", "denied"), "approved", "", None, {"code": "approved"},
                  "" + M("已代为确认 w", "approved"), M("已代为确认 w", "approved")[:3]):
            self.assertFalse(ok(x), repr(x))

    def press(self, got):
        self.ui.agent_exited = lambda n: False
        self.ui.screen = lambda n, h=0, fresh=False: ""
        self.ui._approval_screen = lambda n: ""
        self.ui._ask_choice = lambda t, n: "ok"
        self.ui.hubstate.press_pure_yes = lambda *a, **k: got
        return self.ui._panel_approve("w", seen="x")

    def test_panel_approve_has_code_only_when_pressed(self):
        self.assertTrue(self.hs.approved(self.press("ok")))
        for got in ("no_yes", "partial", "moved", "question", "unreadable", "", None):
            self.assertFalse(self.hs.approved(self.press(got)), got)

    def serve(self):
        srv = self.ui.ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def post(self, base, body):
        self.ui.token_ok = lambda t: t == "t"
        r = urllib.request.Request(base + "/api/act", data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "X-UI-Token": "t", "Origin": base})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=10) as f:
            return json.loads(f.read())

    def test_reply_carries_the_code(self):
        base = self.serve()
        M = self.hs.Msg
        for msg, code in ((M("已代为确认 w", "approved"), "approved"), (M("已拒绝", "denied"), "denied"),
                          ("确认框刚才变了，没有替你按回车。", ""), ("已代为确认 w", ""), ({"ok": True, "code": "approved"}, "")):
            self.ui.action = lambda d, m=msg: m
            got = self.post(base, {"act": "approve", "name": "w"})
            self.assertEqual((got["msg"], got["code"]), (msg, code))
        self.ui.action = lambda d: (_ for _ in ()).throw(RuntimeError("坏了"))
        got = self.post(base, {"act": "approve", "name": "w"})
        self.assertEqual((got["ok"], got["code"]), (False, ""))

    def test_no_text_matching_left(self):
        """批没批成功，前后台都不许再看文字。"""
        for f in ("ui.py", "ui.html"):
            s = (util.ROOT / f).read_text()
            self.assertNotRegex(s, r'startswith\("已代为确认|/\^?已代为确认|includes\("已代为确认|"已代为确认" in')


if __name__ == "__main__":
    unittest.main()
