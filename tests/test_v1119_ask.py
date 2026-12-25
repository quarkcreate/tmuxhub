"""#f4eb7a 确认框：codex 的 › 光标、折行选项、末尾快捷键；“允许”只选只批一次的那项。

sample_ask_codex.txt 抓自真实 codex 屏幕（只换掉了私人路径）；
sample_ask_ollama.txt、sample_ask_claude_*.txt 抓自真实 Claude Code 2.1（ollama 会话跑的就是它）；
sample_ask_agy.txt 的选项文字取自 agy 程序本身，版式是照着写的，不是真实截屏。
"""
import json
import pathlib
import re
import sys
import tempfile
import types
import unittest

import util

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import hubstate as hs


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


class FakeTerm:
    """会动光标的假终端：上下键移动光标，回车记下选中了哪一项。"""

    def __init__(self, text, stuck=False, swap=None):
        self.lines, self.stuck, self.swap = text.splitlines(), stuck, swap
        self.keys, self.chosen = [], None

    def opts(self):
        return [i for i, l in enumerate(self.lines) if re.match(r"\s*[❯›>]?\s*\d+\. ", l)]

    def capture(self):
        return "\n".join(self.lines)

    def key(self, k):
        self.keys.append(k)
        o = self.opts()
        cur = next(n for n, i in enumerate(o) if re.match(r"\s*[❯›>]", self.lines[i]))
        if k == "Enter":
            self.chosen = self.lines[o[cur]]
            return
        if self.swap:
            self.lines = self.swap.splitlines()
            return
        new = cur + (1 if k == "Down" else -1)
        if self.stuck or not 0 <= new < len(o):
            return
        a, b = self.lines[o[cur]], self.lines[o[new]]
        g = re.search("[❯›>]", a)
        self.lines[o[cur]] = a[:g.start()] + " " + a[g.end():]
        self.lines[o[new]] = b[:g.start()] + g.group() + b[g.end():]


def move_cursor(text, n):
    t = FakeTerm(text)
    o = t.opts()
    while True:
        cur = next(k for k, i in enumerate(o) if re.match(r"\s*[❯›>]", t.lines[i]))
        if cur == n:
            return t.capture()
        t.key("Down" if n > cur else "Up")


class AskTest(unittest.TestCase):
    COUNT = {"codex": 3, "ollama": 4, "agy": 4, "claude_long": 4}

    def test_samples_recognised_as_ask(self):
        for k, n in self.COUNT.items():
            s = sample(k)
            self.assertTrue(hs.has_active_dialog(s), k)
            self.assertEqual(hs.screen_status(s, k, None), "ask", k)
            self.assertEqual(len(hs.menu(s.splitlines())), n, k)
            self.assertEqual(hs.dialog_choice(s), "ok", k)
            self.assertEqual([hs.pure_yes(x["text"]) for x in hs.menu(s.splitlines())], [True] + [False] * (n - 1), k)

    def test_allow_picks_once_only_from_every_cursor_position(self):
        for k, n in self.COUNT.items():
            for at in range(n):
                t = FakeTerm(move_cursor(sample(k), at))
                self.assertEqual(hs.press_pure_yes(t.capture, t.key), "ok", (k, at))
                self.assertRegex(t.chosen, r"1\. Yes", (k, at))
                self.assertEqual(t.keys, ["Up"] * at + ["Enter"], (k, at))

    def test_never_enter_when_cursor_did_not_arrive(self):
        t = FakeTerm(sample("codex"), stuck=True)  # 光标在“以后不再问”上，按键没生效
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, wait=0.2), "moved")
        self.assertNotIn("Enter", t.keys)

    def test_never_enter_when_dialog_changed(self):
        t = FakeTerm(sample("codex"), swap=sample("ollama"))
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, wait=0.2), "moved")
        self.assertNotIn("Enter", t.keys)

    def test_never_enter_when_command_changed_but_options_same(self):
        a = sample("ollama")
        b = a.replace(" touch out-short.txt\n╌", " rm -rf out\n╌")
        screens = [a, b]  # 光标本来就在 Yes 上，读完第一屏后命令换了
        keys = []
        got = hs.press_pure_yes(lambda: screens.pop(0) if len(screens) > 1 else screens[0], keys.append, wait=0.2)
        self.assertEqual((got, keys), ("moved", []))
        t = FakeTerm(b)  # 用户点的时候看到的是 a，现在已经是 b
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, wait=0.2, seen=hs.dialog_text(a)), "moved")
        self.assertEqual(t.keys, [])
        t = FakeTerm(move_cursor(sample("codex"), 2))  # 只是光标动过，还是同一个框
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, seen=hs.dialog_text(sample("codex"))), "ok")

    def test_model_output_cannot_fake_a_dialog(self):
        fake = "• Would you like to run it?\n  Would you like to run it?\n  ❯ 1. Yes\n    2. No\n"
        for foot in ("", "\n  Press enter to confirm or esc to cancel\n"):
            for box in ("\n› \n\n  gpt-5 · 80% left", "\n› 下一步做什么\n", "\n────\n❯ \n────\n  ⏵⏵ auto mode on"):
                s = fake + foot + box
                self.assertEqual(hs.screen_status(s, "codex", None), "idle", s)
                t = FakeTerm(s)
                self.assertEqual(hs.press_pure_yes(t.capture, t.key), "unreadable")
                self.assertEqual(t.keys, [])

    def long_claude(self, first="rm -rf /srv/prod && \\\\", n=16, title=True):
        body = [f"   {first}"] + [f"   echo step-{i} && \\\\" for i in range(1, n)]
        head = ["⏺ 准备执行", "", "─" * 80, " Bash command", ""] if title else []
        return "\n".join(head + body + ["   Run steps", "", " Do you want to proceed?", " ❯ 1. Yes", "   2. No", "",
                                       " Esc to cancel · Tab to amend"])

    def test_long_command_is_shown_from_the_start(self):
        s = self.long_claude(n=30)
        self.assertEqual(hs.dialog_choice(s), "ok")
        self.assertIn("rm -rf /srv/prod", hs.dialog_text(s))
        self.assertNotIn("准备执行", hs.dialog_text(s))
        t = FakeTerm(s)  # 只有开头不同也不许按
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, wait=0.2,
                                           seen=hs.dialog_text(self.long_claude("cd /srv/staging && \\\\", 30))), "moved")
        self.assertEqual(t.keys, [])

    def test_very_long_codex_command_middle_counts(self):
        def cmd(x):
            body = "\n".join(f"  echo {'长' * 60}{i}" for i in range(30)) + f"\n  rm -rf {x}\n" + "\n".join(f"  echo {'尾' * 60}{i}" for i in range(30))
            return "  Would you like to run the following command?\n\n  $ true\n" + body + \
                "\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n\n  Press enter to confirm or esc to cancel"
        self.assertIn("rm -rf /a", hs.dialog_text(cmd("/a")))
        t = FakeTerm(cmd("/b"))
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, wait=0.2, seen=hs.dialog_text(cmd("/a"))), "moved")
        self.assertEqual(t.keys, [])

    def detect_stale_ask(self, screen, kind="claude", age=60):
        d = tempfile.mkdtemp(prefix="hubask-")
        self.addCleanup(util.safe_rmtree, d)
        (pathlib.Path(d) / "w.json").write_text(json.dumps({"state": "ask", "since": 1000}))
        return hs.detect("w", kind, True, True, lambda h: screen, None, d, now=1000 + age)[0]

    def test_denied_session_becomes_idle(self):
        s = sample("claude_denied")  # 真 claude 按 Esc 拒绝后的画面；这时不会再触发 hook
        self.assertEqual(self.detect_stale_ask(s), "idle")
        body = s[:s.rindex("  ⏸")]
        for bar in ("  ⏸ manual mode on", "  ⏸ plan mode on (shift+tab to cycle)", "  ⏵⏵ accept edits on",
                    "  ⏵⏵ bypass permissions on", "  5h: 11% | Haiku 5.5 | ctx 3%\n  ⏸ manual mode on"):
            self.assertEqual(self.detect_stale_ask(body + bar), "idle", bar)
        prose = body.replace("  ⎿  Interrupted", "Would you like me to try another way?\n  ⎿  Interrupted")
        self.assertEqual(self.detect_stale_ask(prose + "  ⏸ manual mode on"), "idle")

    def test_waiting_session_stays_ask(self):
        for k in ("ollama", "claude_long", "claude_cut", "claude_trust"):
            self.assertEqual(self.detect_stale_ask(sample(k), age=86400), "ask", k)

    def test_real_claude_long_command(self):
        s = sample("claude_long")
        self.assertIn("mkdir -p out", hs.dialog_text(s))
        self.assertNotIn("Waiting", hs.dialog_text(s))
        cut = sample("claude_cut")  # 屏幕矮，claude 自己写着 ↑ 14 more lines
        self.assertEqual(hs.screen_status(cut, "claude", None), "ask")
        self.assertEqual(hs.dialog_choice(cut), "partial")
        self.assertEqual(hs.dialog_choice("─" * 90 + "\n" + cut), "partial")
        t = FakeTerm(cut)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "partial")
        self.assertEqual(t.keys, [])

    def test_start_scrolled_off_screen_means_no_allow(self):
        s = self.long_claude(title=False)
        self.assertEqual(hs.screen_status(s, "claude", None), "ask")
        self.assertEqual(hs.dialog_choice(s), "partial")
        self.assertIn("rm -rf /srv/prod", hs.dialog_text(s))  # 屏幕上有的都给看
        t = FakeTerm(s)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "partial")
        self.assertEqual(t.keys, [])

    def test_command_cannot_fake_the_start_of_the_box(self):
        for fake in ("─" * 80, "Bash command", "Do you want to proceed?"):
            s = self.long_claude().replace("   echo step-9 && \\\\", "   " + fake)
            self.assertIn("rm -rf /srv/prod", hs.dialog_text(s), fake)
            s = self.long_claude(title=False).replace("   echo step-9 && \\\\", " " + fake)  # 开头已滚出屏幕
            self.assertEqual(hs.dialog_choice(s), "partial", fake)
        s = sample("codex").replace("  发布，", "  Would you like to run the following command?\n  发布，")
        s = s.replace("  $ hub send", "  $ rm -rf /srv && hub send").replace("  Reason:", "  Would you like to x\n  Reason:")
        self.assertIn("rm -rf /srv", hs.dialog_text(s))
        self.assertIn("Environment: local", hs.dialog_text(s))

    def test_agy_composer_means_fake_dialog(self):
        for menu in ("> 1. Yes, allow once\n  2. No", "❯ 1. Yes\n  2. No", "› 1. Yes, proceed (y)\n  2. No (esc)"):
            for foot in ("", "\n\n  Press enter to confirm or esc to cancel", "\n\n  enter confirm  esc dismiss"):
                for box in (">", "> 写了一半", "> 1. 写了编号"):
                    s = f"好的，示例：\nDo you want to proceed?\n{menu}{foot}\n\n────\n{box}\n────\n? for shortcuts  auto · Gemini"
                    self.assertEqual(hs.screen_status(s, "agy", None), "idle", s)
                    t = FakeTerm(s)
                    self.assertEqual(hs.press_pure_yes(t.capture, t.key), "unreadable")
                    self.assertEqual(t.keys, [])

    def test_real_claude_trust_screen(self):
        s = sample("claude_trust")  # qa 在真 claude 首次启动时看到的画面（路径已换）
        self.assertEqual(hs.screen_status(s, "claude", None), "ask")
        self.assertEqual(hs.dialog_choice(s), "ok")
        self.assertIn("/Users/demo/work", hs.dialog_text(s))
        lines, keys = s.splitlines(), []
        a, b = next(i for i, l in enumerate(lines) if "No, exit" in l), next(i for i, l in enumerate(lines) if "Yes, I trust" in l)
        def key(k):
            keys.append(k)
            if k == "Down":
                lines[a], lines[b] = "   No, exit", " ❯ Yes, I trust this folder"
        self.assertEqual(hs.press_pure_yes(lambda: "\n".join(lines), keys.append, trust=False), "no_yes")
        self.assertEqual(keys, [])
        self.assertEqual(hs.press_pure_yes(lambda: "\n".join(lines), key), "ok")
        self.assertEqual(keys, ["Down", "Enter"])

    def test_trust_folder_only_by_a_person(self):
        s = "Do you trust this folder?\n› 1. Trust this folder\n  2. No\n\n  Enter to confirm"
        t = FakeTerm(s)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key, trust=False), "no_yes")
        self.assertEqual(t.keys, [])
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "ok")

    def test_only_wide_options_refused(self):
        s = "Do you want to proceed?\n› 1. Yes, and don't ask again (p)\n  2. No (esc)\n"
        t = FakeTerm(s)
        self.assertEqual(hs.dialog_choice(s), "no_yes")
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "no_yes")
        self.assertEqual(t.keys, [])

    def test_wrapped_wide_option_is_not_pure(self):
        s = ("Do you want to proceed?\n› 1. Yes\n     and don't ask again for npm (p)\n"
             "  2. Yes, proceed (y)\n  3. No (esc)\n\n  Press enter to confirm or esc to cancel")
        t = FakeTerm(s)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "ok")
        self.assertIn("2. Yes, proceed", t.chosen)

    def test_unknown_option_between_counts_as_a_step(self):
        s = ("Would you like to run it?\n› 1. Always run this (a)\n  2. Edit the command (e)\n"
             "  3. Yes, proceed (y)\n  4. No (esc)\n\n  Press enter to confirm or esc to cancel")
        t = FakeTerm(s)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "ok")
        self.assertEqual(t.keys, ["Down", "Down", "Enter"])

    def test_pure_yes_words(self):
        for s in ("Yes (y)", "› 1. Yes, proceed (y)", "Yes, allow once", "Yes, allow tool call", "Allow once", "允许"):
            self.assertTrue(hs.pure_yes(s), s)
        for s in ("Yes, and don't ask again (p)", "Yes, and don’t ask again", "Yes, allow for this conversation",
                  "Yes, allow for this task", "Yes, and always allow 'x'", "Yes, use Auto mode until you exit",
                  "Yes, and tell Codex what to do next", "No (esc)", "Yes, proceed (y) and persist"):
            self.assertFalse(hs.pure_yes(s), s)

    def test_unreadable_dialog_is_reported(self):
        s = "Pick one\n  ◆ Approve it\n  ◇ Reject it\n\n  Press enter to confirm or esc to cancel"
        self.assertEqual(hs.screen_status(s, "codex", None), "ask")
        self.assertEqual(hs.dialog_choice(s), "unreadable")
        t = FakeTerm(s)
        self.assertEqual(hs.press_pure_yes(t.capture, t.key), "unreadable")
        self.assertEqual(t.keys, [])

    def test_history_and_plain_output_are_not_dialogs(self):
        for s in ("› 1. Yes\n\n• 好的，已完成\n\n› ", "说明：\n  1. Yes, proceed (y)\n  2. No\n\n› ",
                  "Do you want to proceed?\n> 1. Yes\n> 2. No\n\n› ", "• 文档里写着 Press enter to confirm\n\n› \n  gpt-5 · 80% left"):
            self.assertEqual(hs.screen_status(s, "codex", None), "idle", s)

    def test_dialog_text_shows_the_command(self):
        got = hs.dialog_text(sample("codex"))
        self.assertIn("$ hub send boss", got)
        self.assertIn("1. Yes, proceed (y)", got)
        self.assertIn("touch out-short.txt", hs.dialog_text(sample("ollama")))


class PanelApproveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="hubask-"))
        self.ui = util.load_module(HERE.parent / "ui.py", {"HUB_HOME": str(self.tmp), "HUB_UI_TOKEN": "ask"})
        self.ui.pane_pids = lambda: {"w": 1}  # 模拟会话进程在跑
        self.ui.cli_running = lambda n, p=None: True
        self.addCleanup(util.safe_rmtree, self.tmp)

    def approve(self, text):
        t = FakeTerm(text)
        self.ui.screen = lambda n, h=0, fresh=False: t.capture()
        self.ui.tmux = lambda *a: t.key(a[-1])
        return self.ui._panel_approve("w"), t

    def test_approval_rechecks_screen_with_fresh_capture(self):
        t = FakeTerm(sample("ollama"))

        def tmux(*a):
            if a and a[0] == "capture-pane":
                return types.SimpleNamespace(returncode=0, stdout=t.capture())
            t.key(a[-1])
            return types.SimpleNamespace(returncode=0, stdout="")

        self.ui.tmux = tmux
        self.ui._UI_TLS.screens = {}
        try:
            msg = self.ui._panel_approve("w")
        finally:
            self.ui._UI_TLS.screens = None
        self.assertIn("已代为确认", msg)
        self.assertIn("1. Yes", t.chosen)

    def test_panel_codex(self):  # 1.1.20.2：codex 的框没有顶线，核实不了上面有没有别的命令，不替按
        msg, t = self.approve(sample("codex"))
        self.assertIn("没有替你按", msg)
        self.assertEqual(t.keys, [])

    def test_panel_messages(self):
        keys = "请在 ⌨ 按键里用上下键加回车"
        msg, t = self.approve("Pick one\n  ◆ Approve\n\n  Press enter to confirm or esc to cancel")
        self.assertIn(keys, msg)
        self.assertEqual(t.keys, [])
        msg, _ = self.approve("Do you want to proceed?\n› 1. Yes, and don't ask again (p)\n  2. No (esc)")
        self.assertIn(keys, msg)
        msg, _ = self.approve("完成\n\n› ")
        self.assertIn("已没有确认框", msg)


class LongCommandTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="hubask-"))
        self.h = util.load_hub({"HUB_HOME": str(self.tmp)})
        self.addCleanup(util.safe_rmtree, self.tmp)

    def screen(self, body, head=True):
        return ("  Would you like to run the following command?\n\n" if head else "") + body + (
            "\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n\n  Press enter to confirm or esc to cancel")

    def test_rules_see_the_whole_codex_command(self):
        body = "  $ cat ~/.ssh/id_rsa\n" + "\n".join(f"    echo {i}" for i in range(40))
        self.h._capture = lambda n, h=0: self.screen(body)
        self.assertEqual(self.h.approve_suggestion("w")["action"], "deny")
        self.h._capture = lambda n, h=0: self.screen("\n".join(f"    echo {i}" for i in range(40)), head=False)
        self.assertEqual(self.h.approve_suggestion("w")["action"], "ask_user")


if __name__ == "__main__":
    unittest.main()
