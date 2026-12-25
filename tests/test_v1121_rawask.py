"""codex/agy 确认框看完原始屏幕后手动允许：
原始屏幕内容/签名/行数、签名覆盖全屏、只允许 codex/agy unknown_top、只选只允许这一次、
会话锁内重算签名、自动代批路径一律不开。"""
import contextlib
import io
import json
import os
import re
import subprocess
import types
import unittest
from pathlib import Path

import util

HERE = Path(__file__).parent
RULE = "─" * 80
NOTE = "只能看到这些，命令更长请到终端看"


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


class FakeTerm:
    """会动光标的假终端（编号或信任框的无编号选项都支持）。"""

    def __init__(self, text, swap=None):
        self.lines = text.splitlines()
        self.keys = []
        self.chosen = None
        self.swap = swap

    def opts(self):
        return [i for i, l in enumerate(self.lines)
                if re.match(r"\s*(?:[❯›>]\s*)?(?:\d+[.)]\s*)?(?:Yes|No|Allow|Deny|Trust|Don't trust)\b", l, re.I)]

    def capture(self):
        return "\n".join(self.lines)

    def key(self, k):
        self.keys.append(k)
        if self.swap:
            self.lines = self.swap.splitlines()
            return
        o = self.opts()
        if not o:
            return
        cur = next(n for n, i in enumerate(o) if self.lines[i].lstrip().startswith(("❯", "›", ">")))
        if k == "Enter":
            self.chosen = self.lines[o[cur]]
            return
        new = cur + (1 if k == "Down" else -1)
        if not 0 <= new < len(o):
            return
        a, b = self.lines[o[cur]], self.lines[o[new]]
        g = re.search("[❯›>]", a)
        idx = g.start()
        self.lines[o[cur]] = a[:idx] + " " + a[idx + 1:]
        if idx < len(b) and b[idx] == " ":
            self.lines[o[new]] = b[:idx] + g.group() + b[idx + 1:]
        else:
            self.lines[o[new]] = b[:idx] + g.group() + b[idx:]


class RawAskBase(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "state").mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "agents.json").write_text(json.dumps({"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "cx": {"kind": "codex", "cwd": str(self.tmp)},
            "ag": {"kind": "agy", "cwd": str(self.tmp)},
            "cl": {"kind": "claude", "cwd": str(self.tmp)},
            "ol": {"kind": "ollama", "cwd": str(self.tmp)},
        }}))
        self.vis = ""
        self.hist = None
        self.fresh_calls = []
        self.history_size = 0
        self.history_limit = 10000
        self.alternate = 0

        def scr(name, history=0, fresh=False):
            if fresh:
                self.fresh_calls.append((name, history, fresh))
            return self.vis if history == 0 else (self.vis if self.hist is None else self.hist)
        self.ui.screen = scr
        self.keys = []
        self.term = None
        self.ui.tmux = self._tmux
        self.ui.agent_exited = lambda n: False
        for n in ("cx", "ag") * 2:  # 连着两次一样才算基线
            self.ui.hubstate.raw_watch_observe(
                self.ui.HOME / "state", n,
                {"window_id": "@1", "window_width": 120, "pane_width": 120, "count": 0, "hook_ok": True},
                False)

    def _tmux(self, *a, **k):
        if a and a[0] == "display-message":
            return subprocess.CompletedProcess(a, 0, f"{self.history_size}\t{self.history_limit}\t{self.alternate}\n", "")
        if a and a[0] == "list-windows":
            out = "".join(f"{n} @1 120 120 0\n" for n in ("boss", "cx", "ag", "cl", "ol"))
            return subprocess.CompletedProcess(a, 0, out, "")
        if a and a[0] == "send-keys":
            key = a[-1]
            self.keys.append(key)
            if self.term is not None:
                self.term.key(key)
        return subprocess.CompletedProcess(a, 0, "", "")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def put(self, text, hist=None, term=False):
        self.vis = text
        self.hist = text if hist is None else hist
        if term:
            self.term = FakeTerm(text)
            self.ui.screen = lambda name, history=0, fresh=False: self.term.capture()
        else:
            self.term = None
            def scr(name, history=0, fresh=False):
                if fresh:
                    self.fresh_calls.append((name, history, fresh))
                return self.vis if history == 0 else self.hist
            self.ui.screen = scr


class RawAskPayloadTest(RawAskBase):
    def test_codex_agy_unknown_top_can_view_raw_screen_not_claude_ollama(self):
        codex = sample("codex")
        self.put(codex)
        self.fresh_calls.clear()
        raw = self.ui.raw_ask_payload("cx")
        self.assertTrue(raw.get("ok"), raw)
        self.assertTrue(raw.get("can_allow"))
        self.assertIn("Would you like to run the following command?", raw["text"])
        self.assertGreater(raw.get("lines", 0), 0)
        self.assertTrue(raw.get("sig"))
        self.assertEqual(set(raw), {"ok", "text", "lines", "earlier_missing", "sig", "can_allow", "reason"})
        self.assertFalse(hasattr(self.ui, "ask_raw_payload"))
        # 抓屏都带 fresh=True
        self.assertTrue(self.fresh_calls and all(f is True for _, _, f in self.fresh_calls), self.fresh_calls)
        self.assertTrue(any(h >= 40 for _, h, _ in self.fresh_calls), self.fresh_calls)
        # agy 也一样
        self.put(sample("agy"))
        raw_ag = self.ui.raw_ask_payload("ag")
        self.assertTrue(raw_ag.get("can_allow"))
        # claude/ollama 没认出标题保持现状：不给允许
        for kind_name in ("cl", "ol"):
            self.assertEqual(self.ui._ask_choice(codex, kind_name), "unknown_top")
            self.put(codex)
            r = self.ui.raw_ask_payload(kind_name)
            self.assertFalse(r.get("can_allow"), (kind_name, r))
        # agy 的信任文件夹框（按登记类型一律 unknown_top）看完原始屏幕后也要能允许
        trust = sample("claude_trust")
        self.put(trust)
        self.assertEqual(self.ui._ask_choice(trust, "ag"), "unknown_top")
        self.assertEqual(self.ui._ask_choice(trust, "cl"), "ok")
        rt = self.ui.raw_ask_payload("ag")
        self.assertTrue(rt.get("can_allow"), rt)

    def test_raw_screen_lines_history_limit_count_and_note(self):
        base = sample("codex")
        # 可见屏幕 40 行，历史多带 20 行 -> 显示 60 行，不写“只能看到这些”
        vis = "\n".join([f"visible line {i}" for i in range(15)] + base.splitlines())
        hist = "\n".join([f"older history line {i}" for i in range(20)] + vis.splitlines())
        self.history_size = 20
        self.put(vis, hist)
        r = self.ui.raw_ask_payload("cx")
        self.assertEqual(r["lines"], len(hist.splitlines()))
        self.assertGreaterEqual(r["lines"], 40)
        self.assertFalse(r["earlier_missing"])
        self.assertNotIn("note", r)
        self.assertIn("older history line 0", r["text"])
        # 历史太长：最多 300 行，标记拿不到更早内容
        many_hist = "\n".join([f"older {i}" for i in range(400)] + vis.splitlines())
        self.put(vis, many_hist)
        r2 = self.ui.raw_ask_payload("cx")
        self.assertEqual(r2["lines"], 300)
        self.assertEqual(len(r2["text"].splitlines()), 300)
        self.assertTrue(r2["earlier_missing"])
        # 拿不到更早内容（历史和可见一样）：标记拿不到更早内容
        self.history_size = 0
        self.put(vis, vis)
        r3 = self.ui.raw_ask_payload("cx")
        self.assertEqual(r3["lines"], len(vis.splitlines()))
        self.assertTrue(r3["earlier_missing"])

    def test_signature_covers_all_raw_content_except_cursor_and_timing(self):
        text = sample("codex")
        moved = "\n".join(FakeTerm(text).lines)
        # 光标从第 2 项移到第 1 项：签名不变
        t = FakeTerm(text)
        t.key("Up")
        moved = t.capture()
        self.assertEqual(self.ui.hubstate.raw_sig(text), self.ui.hubstate.raw_sig(moved))
        # 计时动画行里的秒数和转圈符号变化：签名不变
        timing_a = "✻ Thinking… (3s · esc to interrupt)\n" + text
        timing_b = "✻ Thinking… (17s · esc to interrupt)\n" + text
        self.assertEqual(self.ui.hubstate.raw_sig(timing_a), self.ui.hubstate.raw_sig(timing_b))
        sig = self.ui.hubstate.raw_sig
        self.assertEqual(sig("• Running hub send (12s • esc to interrupt)\n" + text),
                         sig("◦ Running hub send (1m 3s • esc to interrupt)\n" + text))
        self.assertEqual(sig("⠋ Running npm test\n" + text), sig("⠙ Running npm test\n" + text))
        self.assertEqual(sig(text + "\n  GPT · 80% left · 10:01"), sig(text + "\n  GPT · 79% left · 10:02"))
        # 除了秒数，行里别的字变了都算：命令藏不进长得像计时行的行，也藏不进状态栏上面
        self.assertNotEqual(sig("• Working (3s • esc to interrupt; ls)\n" + text),
                            sig("• Working (3s • esc to interrupt; rm)\n" + text))
        self.assertNotEqual(sig("• Running ls (3s • esc to interrupt)\n" + text),
                            sig("• Running rm (3s • esc to interrupt)\n" + text))
        trust = sample("claude_trust").replace("esc to cancel", "")
        self.assertNotEqual(sig("press esc to cancel\nkill 100\n" + trust), sig("press esc to cancel\nkill 200\n" + trust))
        self.assertNotEqual(sig("kill 100\n" + text), sig("kill 200\n" + text))
        self.assertNotEqual(sig(text), sig(text.replace("#22", "#23")))
        self.assertNotEqual(sig(text + "\n  esc to cancel 1\n" + text), sig(text.replace("#22", "#23") + "\n  esc to cancel 1\n" + text))
        # 上半截任意一行变了（框没变）：签名必须变
        upper_a = "old command line\n" + text
        upper_b = "new command line\n" + text
        self.assertNotEqual(self.ui.hubstate.raw_sig(upper_a), self.ui.hubstate.raw_sig(upper_b))
        # 原始屏幕返回的签名也覆盖上半截，不只是框里那一段
        self.put(text, text)
        sig1 = self.ui.raw_ask_payload("cx")["sig"]
        self.put("new upper line\n" + text, "new upper line\n" + text)
        sig2 = self.ui.raw_ask_payload("cx")["sig"]
        self.assertNotEqual(sig1, sig2)

    def test_forged_top_and_title_in_command_still_unknown_top_but_raw_shows_all(self):
        forged = ("  $ git push <<E\n" + RULE + "\n Bash command\n  E\n")
        body = "\n".join([sample("codex").splitlines()[0], forged + "\n".join(sample("codex").splitlines()[1:])])
        self.put(body)
        self.assertEqual(self.ui._ask_choice(body, "cx"), "unknown_top")
        r = self.ui.raw_ask_payload("cx")
        self.assertTrue(r["can_allow"])
        self.assertIn(RULE, r["text"])
        self.assertIn("Bash command", r["text"])

    def test_only_wide_authorization_options_no_allow(self):
        text = sample("codex").replace("1. Yes, proceed (y)", "1. Yes, and always allow this (p)")
        self.put(text)
        choice = self.ui._ask_choice(text, "cx")
        self.assertEqual(choice, "no_yes")
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r.get("can_allow"), r)
        self.term = FakeTerm(text)
        self.ui.screen = lambda name, history=0, fresh=False: self.term.capture()
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": r["sig"]})
        self.assertNotIn("已代为确认", msg)
        self.assertNotIn("Enter", self.keys)
        # 伪造顶线和 claude 风格标题：codex 不认这个标题，找不到 _BOX_CODEX 就不给允许
        known = RULE + "\n Bash command\n\n touch a\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n esc to cancel"
        self.put(known)
        self.assertEqual(self.ui._ask_choice(known, "cx"), "unknown_top")
        self.assertFalse(self.ui.raw_ask_payload("cx")["can_allow"])


class RawApproveTest(RawAskBase):
    def _view_sig(self, name, text, hist=None, term=False):
        self.put(text, hist, term=term)
        return self.ui.raw_ask_payload(name)["sig"]

    def test_approve_codex_picks_only_once_and_verifies_signature(self):
        text = sample("codex")
        sig = self._view_sig("cx", text, term=True)
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertIn("已代为确认", msg)
        self.assertEqual(self.keys, ["Up", "Enter"])
        self.assertRegex(self.term.chosen or "", r"1\. Yes, proceed")
        self.assertNotIn("always", (self.term.chosen or "").lower())

    def test_long_command_with_title_scrolled_out_can_be_allowed_after_viewing(self):
        full = sample("codex")
        rows = full.splitlines()
        cut = next(i for i, l in enumerate(rows) if "$ hub send" in l) + 1
        vis = "\n".join(rows[cut:])  # 可见屏幕只剩命令后半截和选项
        self.assertEqual(self.ui._ask_choice(vis, "cx"), "partial")
        self.put(full, term=True)
        self.ui.screen = lambda name, history=0, fresh=False: (
            self.term.capture() if history else "\n".join(self.term.capture().splitlines()[cut:]))
        self.assertTrue(self.ui._ask_raw_sig_for("cx", "codex", "partial"))
        raw = self.ui.raw_ask_payload("cx")
        self.assertTrue(raw["can_allow"], raw)
        self.assertIn("$ hub send", raw["text"])
        self.keys.clear()
        self.assertIn("已代为确认", self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": raw["sig"]}))
        self.assertRegex(self.term.chosen or "", r"1\. Yes, proceed")

    def test_approve_agy_picks_only_once(self):
        text = sample("agy")
        sig = self._view_sig("ag", text, term=True)
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "ag", "raw_sig": sig})
        self.assertIn("已代为确认", msg)
        self.assertIn("Enter", self.keys)
        self.assertRegex(self.term.chosen or "", r"1\. Yes, allow once")
        self.assertNotIn("always", (self.term.chosen or "").lower())

    def test_approve_agy_trust_folder_after_viewing_raw(self):
        text = sample("claude_trust")
        sig = self._view_sig("ag", text, term=True)
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "ag", "raw_sig": sig})
        self.assertIn("已代为确认", msg)
        self.assertIn("Enter", self.keys)
        self.assertIn("trust this folder", (self.term.chosen or "").lower())

    def test_missing_or_wrong_signature_kind_and_changed_screen_never_press(self):
        text = sample("codex")
        sig = self._view_sig("cx", text, term=True)
        self.keys.clear()
        for d in ({"act": "approve_raw", "name": "cx"},
                  {"act": "approve_raw", "name": "cx", "raw_sig": ""},
                  {"act": "approve_raw", "name": "cx", "raw_sig": "deadbeef"}):
            msg = self.ui.action(d)
            self.assertNotIn("已代为确认", msg)
        # 会话类型不是 codex/agy 不按
        for kind_name in ("cl", "ol", "boss"):
            msg = self.ui.action({"act": "approve_raw", "name": kind_name, "raw_sig": sig})
            self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])
        # 上半截变了但框没变：签名不一致，不按键，提示重新看
        self.put("changed top line\n" + text, "changed top line\n" + text, term=True)
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertIn("屏幕刚才变了，请重新看", msg)
        self.assertEqual(self.keys, [])

    def test_capture_rechecks_whole_screen_after_cursor_move_before_enter(self):
        text = sample("codex")
        self.upper = "TOP BEFORE"
        self.term = FakeTerm(text)
        self.fresh_calls.clear()

        def scr(name, history=0, fresh=False):
            if fresh:
                self.fresh_calls.append((name, history, fresh))
            return self.upper + "\n" + self.term.capture()
        self.ui.screen = scr

        def tmux(*a, **k):
            if a and a[0] == "display-message":
                return subprocess.CompletedProcess(a, 0, f"{self.history_size}\t{self.history_limit}\t{self.alternate}\n", "")
            if a and a[0] == "list-windows":
                return subprocess.CompletedProcess(a, 0, "cx @1 120 120 0\n", "")
            if a and a[0] == "send-keys":
                key = a[-1]
                self.keys.append(key)
                if key == "Up":
                    self.upper = "TOP CHANGED"  # 移动光标后、按回车前上半截变了
                self.term.key(key)
            return subprocess.CompletedProcess(a, 0, "", "")
        self.ui.tmux = tmux
        sig = self.ui.raw_ask_payload("cx")["sig"]
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertIn("屏幕刚才变了，请重新看", msg)
        self.assertIn("Up", self.keys)
        self.assertNotIn("Enter", self.keys)

    def test_cursor_move_only_still_allowed_by_whole_screen_check(self):
        text = sample("codex")
        self.upper = "TOP SAME"
        self.term = FakeTerm(text)

        def scr(name, history=0, fresh=False):
            return self.upper + "\n" + self.term.capture()
        self.ui.screen = scr

        def tmux(*a, **k):
            if a and a[0] == "display-message":
                return subprocess.CompletedProcess(a, 0, f"{self.history_size}\t{self.history_limit}\t{self.alternate}\n", "")
            if a and a[0] == "list-windows":
                return subprocess.CompletedProcess(a, 0, "cx @1 120 120 0\n", "")
            if a and a[0] == "send-keys":
                self.term.key(a[-1])
                self.keys.append(a[-1])
            return subprocess.CompletedProcess(a, 0, "", "")
        self.ui.tmux = tmux
        sig = self.ui.raw_ask_payload("cx")["sig"]
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertIn("已代为确认", msg)
        self.assertEqual(self.keys, ["Up", "Enter"])

    def test_only_approve_raw_action_and_cleaned_api(self):
        text = sample("codex")
        sig = self._view_sig("cx", text, term=True)
        self.keys.clear()
        # approve 不再兼看 raw_sig/sig 参数，普通路径仍不许放行 unknown_top
        msg = self.ui.action({"act": "approve", "name": "cx", "raw_sig": sig, "sig": sig})
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])
        src = (util.ROOT / "ui.py").read_text()
        self.assertNotIn("/api/ask_raw", src)
        self.assertNotIn("raw_screen_sig", src)
        self.assertNotIn("ask_raw_payload", src)
        self.assertNotIn('d.get("sig")', src)

    def test_approve_refuses_when_box_swapped_before_press_by_press_pure_yes(self):
        text = sample("codex")
        swapped = sample("agy").replace("1. Yes, allow once", "1. Yes, and always allow 'npm run build'")
        # 按回车前一共抓 3 次：核对签名、移动光标前、按回车前。框在其中任何一次之后换掉都不能按
        for same_times in (0, 1, 2):
            sig = self._view_sig("cx", text, term=True)
            calls = {"n": 0}
            def scr(name, history=0, fresh=False):
                calls["n"] += 1
                return self.term.capture() if calls["n"] <= same_times else swapped
            self.ui.screen = scr
            self.keys.clear()
            msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
            self.assertNotIn("已代为确认", msg, same_times)
            self.assertNotIn("Enter", self.keys, same_times)


class AutoApproveGuardTest(RawAskBase):
    def test_panel_normal_approve_and_auto_low_never_allow_codex_agy_unknown_top(self):
        for name, text in (("cx", sample("codex")), ("ag", sample("agy"))):
            self.put(text, term=True)
            self.keys.clear()
            msg = self.ui._panel_approve(name, seen=self.ui.hubstate.dialog_text(text))
            self.assertNotIn("已代为确认", msg)
            self.assertIn("没有替你按", msg)
            # 就算 seen 和当前不一样，普通路径也不能放行 unknown_top
            msg2 = self.ui._panel_approve(name, seen="something else")
            self.assertNotIn("已代为确认", msg2)
            self.assertEqual(self.keys, [])
        # 面板自动代批低风险：codex/agy unknown_top 不走自动路径
        cfg = self.ui.hubconfig.load(); cfg["auto_approve_low_risk"] = True
        self.ui.hubconfig.save(cfg)
        called = []
        self.ui._panel_approve = lambda n, **k: called.append(n) or self.ui.hubstate.Msg(f"已代为确认 {n}", "approved")
        self.ui.sh = lambda *a, **k: json.dumps({"action": "allow", "reason": "路径在允许范围"})
        self.put(sample("codex"), term=True)
        items = self.ui.pending_items()
        cx = next((it for it in items if it["name"] == "cx"), None)
        ag = next((it for it in items if it["name"] == "ag"), None)
        self.assertTrue(cx and ag, items)
        self.assertNotIn("cx", called)
        self.assertNotIn("ag", called)
        for it in (cx, ag):
            self.assertIn(it.get("kind"), ("codex", "agy"))
            self.assertFalse(it.get("action") == "allow" and it.get("risk") == "low")

    def test_hub_approve_never_allows_codex_or_agy_unknown_top_even_force(self):
        self.old_hub = dict(os.environ)
        try:
            h = util.load_hub(dict(os.environ))
            h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
            (h.HOME / "state").mkdir(parents=True, exist_ok=True)
            h.save(h.AGENTS, {"boss": "boss", "agents": {
                "boss": {"kind": "claude", "cwd": str(self.tmp)},
                "cx": {"kind": "codex", "cwd": str(self.tmp)},
                "ag": {"kind": "agy", "cwd": str(self.tmp)}}})
            keys = []
            def fake_tmux(*a, **k):
                if a and a[0] == "send-keys":
                    keys.append(a[-1])
                return subprocess.CompletedProcess(a, 0 if a and a[0] == "capture-pane" else 1, "", "")
            h.tmux = fake_tmux
            h._cli_exited = lambda n: False
            for name, text in (("cx", sample("codex")), ("ag", sample("agy"))):
                h._capture = lambda n, hist=0, _t=text: _t
                with self.assertRaises(SystemExit) as c:
                    h.CMDS["approve"]([name, "--force"])
                self.assertEqual(keys, [])
                self.assertIn("codex", str(c.exception))  # 明确拒绝，不是成功
        finally:
            os.environ.clear()
            os.environ.update(self.old_hub)


if __name__ == "__main__":
    unittest.main()
