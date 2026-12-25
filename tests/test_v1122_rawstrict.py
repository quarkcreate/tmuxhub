"""codex/agy 看原始屏幕再允许：全历史找最早标题；超长/历史满/找不到标题/抓屏失败都不给允许。"""
import json
import os
import re
import subprocess
import unittest
from pathlib import Path

import util

HERE = Path(__file__).parent
RULE = "─" * 80


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


class FakeTerm:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.keys = []
        self.chosen = None

    def opts(self):
        return [i for i, l in enumerate(self.lines)
                if re.match(r"\s*(?:[❯›>]\s*)?(?:\d+[.)]\s*)?(?:Yes|No|Allow|Deny|Trust|Don't trust)\b", l, re.I)]

    def capture(self):
        return "\n".join(self.lines)

    def key(self, k):
        self.keys.append(k)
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


class RawStrictBase(unittest.TestCase):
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
        }}))
        self.vis = ""
        self.hist = ""
        self.history_size = 100
        self.history_limit = 10000
        self.alternate = 0
        self.fresh_calls = []
        self.keys = []
        self.term = None

        def scr(name, history=0, fresh=False):
            if fresh:
                self.fresh_calls.append((name, history, fresh))
            if self.term is not None:
                return self.term.capture()
            return self.vis if history == 0 else self.hist
        self.ui.screen = scr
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
            return subprocess.CompletedProcess(a, 0, "boss @1 120 120 0\ncx @1 120 120 0\nag @1 120 120 0\n", "")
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

    def put(self, vis, hist=None, term=False):
        self.vis = vis
        self.hist = vis if hist is None else hist
        self.term = FakeTerm(vis) if term else None

    @staticmethod
    def long_codex(n=400, rule=False):
        rows = sample("codex").splitlines()
        title = rows[4]
        head = rows[:15]  # 到命令行末尾
        tail = rows[15:]
        filler = []
        for i in range(n):
            filler.append(f"  step {i:04d} run a harmless command")
            if i == n // 2:
                if rule:
                    filler.append(RULE)
                filler.append("  Would you like to run the following command?")
        return "\n".join(head + filler + tail)


class RawStrictTest(RawStrictBase):
    def test_400_line_box_with_fake_title_in_middle_uses_real_title(self):
        full = self.long_codex(400)
        self.put("\n".join(full.splitlines()[-25:]), full)
        r = self.ui.raw_ask_payload("cx")
        self.assertTrue(r["can_allow"], r)
        lines = r["text"].splitlines()
        self.assertEqual(lines, full.splitlines()[-len(lines):])
        first = next(i for i, l in enumerate(lines) if "Would you like to run" in l)
        self.assertLessEqual(first, 20)  # 真标题在最前面，上面最多带 20 行
        self.assertIn("step 0000", r["text"])

    def test_fake_horizontal_rule_in_command_does_not_hide_real_title(self):
        full = self.long_codex(400, rule=True)
        self.put("\n".join(full.splitlines()[-25:]), full)
        r = self.ui.raw_ask_payload("cx")
        self.assertTrue(r["can_allow"], r)
        lines = r["text"].splitlines()
        self.assertEqual(lines, full.splitlines()[-len(lines):])
        first = next(i for i, l in enumerate(lines) if "Would you like to run" in l)
        self.assertLessEqual(first, 20)  # 真标题在最前面，上面最多带 20 行
        self.assertIn("step 0000", r["text"])
        self.assertIn(RULE, r["text"])

    def test_title_to_end_over_3000_lines_is_denied(self):
        full = self.long_codex(3001, rule=False)
        self.put("\n".join(full.splitlines()[-25:]), full)
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("3000", r["reason"])
        self.assertIn("step 0000", r["text"])

    def test_long_wrapped_line_across_screen_top_can_still_allow(self):
        text = sample("codex")
        long = "x" * 600
        self.put(long[480:] + "\n" + text, long + "\n" + text)  # 当前屏幕从长行的后半截开始
        self.assertTrue(self.ui.raw_ask_payload("cx")["can_allow"])

    def test_widened_window_does_not_hide_full_history(self):
        rows = sample("codex").splitlines()
        for width, count in ((230, 2800), (78, 4100)):  # 80 列或 40 列的窗口里都超过 8000 行，拉宽后看着没满
            with self.subTest(width):
                body = "\n".join("  " + "y" * width for _ in range(count))
                full = "\n".join([body] + rows)
                self.history_size = 2830
                self.put(full)
                r = self.ui.raw_ask_payload("cx")
                self.assertFalse(r["can_allow"], r["reason"])
                self.assertIn("滚动历史", r["reason"])

    def test_alternate_screen_is_never_allowed(self):
        # 真 codex 0.180 默认用备用画面：alternate_on=1、history_size=0
        text = sample("codex")
        self.history_size, self.alternate = 0, 1
        self.put(text, term=True)
        r = self.ui.raw_ask_payload("cx")
        self.assertTrue(r["ok"])
        self.assertIn("Would you like to run", r["text"])  # 照样能看
        self.assertFalse(r["can_allow"], r)
        self.assertIn("全屏画面", r["reason"])
        self.keys.clear()
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": r["sig"]})
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])

    def test_trailing_spaces_do_not_count_as_history(self):
        text = sample("codex")
        self.history_size = 4100
        self.put("\n".join(["short" + " " * 195] * 4100) + "\n" + text)
        self.assertTrue(self.ui.raw_ask_payload("cx")["can_allow"])

    def test_lines_above_title_are_shown(self):
        full = "\n".join(f"above {i}" for i in range(100)) + "\n" + self.long_codex(400)
        self.put("\n".join(full.splitlines()[-25:]), full)
        lines = self.ui.raw_ask_payload("cx")["text"].splitlines()
        self.assertEqual(next(i for i, l in enumerate(lines) if "Would you like to run" in l), 20)
        self.assertIn("above 99", lines)

    def test_history_near_full_or_unknown_is_denied(self):
        text = sample("codex")
        self.put(text)
        self.history_size, self.history_limit = 9000, 10000
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertTrue(any(x in r["reason"] for x in ("滚动历史", "满", "丢", "开头")), r["reason"])
        self.history_size, self.history_limit = 100, 0
        r2 = self.ui.raw_ask_payload("cx")
        self.assertFalse(r2["can_allow"], r2)
        self.assertTrue(r2["reason"])

    def test_normal_codex_agy_trust_and_long_history_short_command_can_allow(self):
        text = sample("codex")
        self.put(text)
        self.assertTrue(self.ui.raw_ask_payload("cx")["can_allow"])
        self.put(sample("agy"))
        self.assertTrue(self.ui.raw_ask_payload("ag")["can_allow"])
        self.put(sample("claude_trust"))
        self.assertTrue(self.ui.raw_ask_payload("ag")["can_allow"])
        filler = "\n".join(f"old chat line {i}" for i in range(5000))
        self.history_size = 5000
        self.put(text, filler + "\n" + text)
        r = self.ui.raw_ask_payload("cx")
        self.assertTrue(r["can_allow"], r)
        self.assertIn("Would you like to run the following command?", r["text"])

    def test_capture_failure_is_denied_with_plain_reason(self):
        self.ui.screen = lambda name, history=0, fresh=False: ""
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"])
        self.assertTrue(r["reason"])
        self.assertNotIn("Traceback", r["reason"])
        self.ui.screen = lambda name, history=0, fresh=False: (_ for _ in ()).throw(RuntimeError("boom"))
        r2 = self.ui.raw_ask_payload("cx")
        self.assertFalse(r2["can_allow"])
        self.assertIn("读取原始屏幕失败", r2["reason"])

    def test_approve_rechecks_history_full_before_enter(self):
        text = sample("codex")
        self.put(text, term=True)
        sig = self.ui.raw_ask_payload("cx")["sig"]
        self.keys.clear()

        def tmux(*a, **k):
            if a and a[0] == "display-message":
                return subprocess.CompletedProcess(a, 0, f"{self.history_size}\t{self.history_limit}\t{self.alternate}\n", "")
            if a and a[0] == "list-windows":
                return subprocess.CompletedProcess(a, 0, "cx @1 120 120 0\n", "")
            if a and a[0] == "send-keys":
                key = a[-1]
                self.keys.append(key)
                self.term.key(key)
                if key == "Up":
                    self.history_size = 9000  # 光标移动后滚动历史满了
            return subprocess.CompletedProcess(a, 0, "", "")

        self.ui.tmux = tmux
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertNotIn("已代为确认", msg)
        self.assertNotIn("Enter", self.keys)
        self.assertTrue(any(x in msg for x in ("滚动历史", "满", "开头", "屏幕")), msg)


if __name__ == "__main__":
    unittest.main()
