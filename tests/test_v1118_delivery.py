"""1.1.18 投递修复：启动就绪等待、回车被吞补按一次、不重复粘贴、与 sent_ts 恢复配合。"""
import contextlib
import io
import os
import time
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class FakeTmux:
    def __init__(self, state):
        self.state = state

    def result(self, rc=0, out="", err=""):
        return type("R", (), {"returncode": rc, "stdout": out, "stderr": err})()

    def __call__(self, *a, **k):
        self.state.setdefault("calls", []).append(a)
        if a and a[0] == "load-buffer":
            self.state["loaded"] = k.get("inp", "")
            return self.result()
        if a and a[0] == "paste-buffer":
            self.state["paste"] = self.state.get("paste", 0) + 1
            if "on_paste" in self.state:
                self.state["on_paste"](self.state.get("loaded", ""))
            return self.result()
        if a and a[0] == "send-keys":
            key = a[-1]
            if key == "Enter":
                self.state["enter"] = self.state.get("enter", 0) + 1
                if "on_enter" in self.state:
                    self.state["on_enter"](self.state["enter"])
            return self.result()
        return self.result()


class Delivery180Base(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env(HUB_DELIVERD_AUTO="0")
        self.saved = dict(os.environ)
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        run(self.h, "add", "a", "claude", "--model", "x", "--cwd", str(self.tmp))
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.state = {"screen": "────\n❯ \n────"}
        self.h._capture = lambda n, history=0: self.state["screen"]
        self.h.tmux = FakeTmux(self.state)
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def queue(self, text="hello", **kw):
        return self.h.inbox_append("a", "tester", text, **kw)

    def prompt_with(self, text):
        return f"────\n❯ {text}\n────"

    def output_clear(self, text=""):
        return f"{text}\n────\n❯ \n────"


class StartupReadyTest(Delivery180Base):
    def test_recent_launch_without_prompt_does_not_paste(self):
        e = self.queue("startup-wait")
        a = self.h.reg()["agents"]["a"]
        self.h._mark_launch("a", a, ts=time.time())
        self.state["screen"] = "Claude Code\nloading..."
        res = self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent.get("tries", 0), 0)
        self.assertNotIn("sent_ts", ent)
        self.assertEqual(self.state.get("paste", 0), 0)
        self.assertFalse(any(r[1] == "sent" for r in res), res)
        # 提示符出现后即可粘贴（仍在上限内也优先认提示符）
        self.state["screen"] = self.prompt_with("")
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter(n):
            self.state["screen"] = self.output_clear("")
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        res2 = self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste"), 1)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent.get("tries"), 1)
        self.assertTrue(any(r[1] in ("sent", "delivered") for r in res2), res2)

    def test_fallback_wait_allows_paste_even_if_prompt_unrecognized(self):
        self.queue("fallback")
        a = self.h.reg()["agents"]["a"]
        self.h._mark_launch("a", a, ts=time.time() - 30)
        self.state["screen"] = "some odd terminal screen\n"
        def on_paste(t):
            self.state["screen"] = self.output_clear(t)
        self.state["on_paste"] = on_paste
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste"), 1)


class EnterRetryTest(Delivery180Base):
    def test_enter_swallowed_once_retry_delivers_once(self):
        e = self.queue("hello-swallow")
        text = self.h._paste_text(e)
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter(n):
            if n >= 2:  # 第一次被吞（仍在输入框）；第二次成功清空
                self.state["screen"] = self.output_clear(text)
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        res = self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "delivered")
        self.assertTrue(ent.get("read"))
        self.assertEqual(ent.get("tries"), 1)
        self.assertEqual(ent.get("enter_retries"), 1)
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)
        self.assertTrue(any(r[1] == "delivered" for r in res), res)
        # 再跑不会再粘/再按 Enter
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)

    def test_enter_always_swallowed_never_delivered_and_never_repastes(self):
        e = self.queue("hello-stuck")
        text = self.h._paste_text(e)
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        self.state["on_paste"] = on_paste  # Enter 永远不改屏幕
        res = self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertTrue(ent.get("input_pending"))
        self.assertEqual(ent.get("tries"), 1)
        self.assertEqual(ent.get("enter_retries"), 1)
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)
        self.assertTrue(any(r[1] == "enter_stuck" for r in res), res)
        for _ in range(4):
            self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)

    def test_long_message_folded_placeholder_is_retried(self):
        e = self.queue("第一行\n第二行\n第三行")
        def on_paste(t):
            self.state["screen"] = self.prompt_with("[Pasted text #1 +3 lines]")
        def on_enter(n):
            if n >= 2:
                self.state["screen"] = self.output_clear("done")
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "delivered")
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)

    def test_confirmation_dialog_blocks_second_enter(self):
        self.queue("dialog-msg")
        dialog = "Do you trust the files in this folder?\n❯ 1. No, exit\n  2. Yes, I trust this folder"
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter(n):
            self.state["screen"] = dialog
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("enter"), 1)  # 只按了第一次回车，没补按
        self.assertEqual(self.state.get("paste"), 1)
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("enter"), 1)
        self.assertEqual(self.state.get("paste"), 1)

    def test_user_own_text_in_input_blocks_second_enter(self):
        self.queue("my-msg")
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter(n):
            self.state["screen"] = self.prompt_with("用户自己打的字")
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("enter"), 1)
        self.assertEqual(self.state.get("paste"), 1)
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("enter"), 1)
        self.assertEqual(self.state.get("paste"), 1)


class ReworkATest(Delivery180Base):
    def test_empty_input_after_first_enter_is_not_delivery_evidence(self):
        self.queue("a1-empty-input")
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter(n):
            # 粘贴和回车一起被吞：输入框空着且输入框外没有短码
            self.state["screen"] = self.output_clear()
        self.state["on_paste"] = on_paste
        self.state["on_enter"] = on_enter
        self.h.deliver_pass(confirm_sec=30)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertNotIn("enter_cleared", ent)
        self.h.deliver_pass(confirm_sec=30)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 1)
        # 直接测 _post_enter_check 也不记 enter_cleared
        x = {"id": "abcdef123456", "from": "x", "text": "direct", "status": "queued"}
        self.h._capture = lambda n, history=0: self.output_clear()
        self.assertEqual(self.h._post_enter_check("a", x), "ok")
        self.assertNotIn("enter_cleared", x)

    def test_long_chinese_wrapped_and_suffix_input_are_recognized(self):
        long = ("请把这次的改动整理成一份简短的说明，写清楚改了什么、为什么改、"
                "测试跑了多少项、还有哪些地方没有验到，写完发给我就行。")
        e = self.h.inbox_append("a", "main/1111", long)
        full = self.h._paste_text(e)
        w = 40
        lines = [full[i:i + w] for i in range(0, len(full), w)]
        rule = "─" * 60
        scr = "\n".join([rule, "❯ " + lines[0]] + ["  " + l for l in lines[1:]] + [rule, "  ? for shortcuts"])
        self.assertTrue(self.h._screen_input_matches_entry(scr, e))
        self.assertTrue(self.h._screen_input_matches_entry(self.prompt_with(full[-30:]), e))

    def test_placeholder_requires_allow_and_matching_line_count(self):
        e = {"id": "abcdef123456", "from": "x", "text": "line1\nline2\nline3", "status": "queued"}
        own = self.prompt_with("[Pasted text #7 +80 lines]")
        self.assertFalse(self.h._screen_input_matches_entry(own, e))
        self.assertFalse(self.h._screen_input_matches_entry(own, e, allow_placeholder=True))
        ph_ok = self.prompt_with("[Pasted text #1 +3 lines]")
        ph_ok2 = self.prompt_with("[Pasted text #1 +2 lines]")
        ph_bad = self.prompt_with("[Pasted text #1 +1 lines]")
        self.assertFalse(self.h._screen_input_matches_entry(ph_ok, e))
        self.assertTrue(self.h._screen_input_matches_entry(ph_ok, e, allow_placeholder=True))
        self.assertTrue(self.h._screen_input_matches_entry(ph_ok2, e, allow_placeholder=True))
        self.assertFalse(self.h._screen_input_matches_entry(ph_bad, e, allow_placeholder=True))
        # 粘贴前认不出空输入框（没有提示符）时不允许把占位符当成本条消息，也不补按
        self.queue("a3-no-prompt")
        def on_paste(t):
            self.state["screen"] = self.prompt_with("[Pasted text #1 +3 lines]")
        self.state["screen"] = "booting without prompt"
        self.state["on_paste"] = on_paste
        self.h.deliver_pass(confirm_sec=30)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter", 0), 0)

    def test_input_content_blocks_other_messages_and_gray_hint_does_not(self):
        # 第一条回车一直被吞，第二条不能粘进同一个输入框
        self.queue("first-stuck")
        self.queue("second-must-wait")
        def on_paste(t):
            self.state["screen"] = self.prompt_with(t)
        self.state["on_paste"] = on_paste
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertTrue(ent.get("input_pending"))
        self.assertEqual(self.state.get("paste"), 1)
        self.h.deliver_pass(confirm_sec=0)
        es = self.h.inbox_read("a")
        self.assertEqual(es[0]["status"], "queued")
        self.assertEqual(es[1]["status"], "queued")
        self.assertEqual(es[1].get("tries", 0), 0)
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 2)
        # 输入框里是用户自己的字：这一轮完全不粘
        self.h.inbox_write("a", [])
        self.queue("blocked-by-user-text")
        self.state["screen"] = self.prompt_with("用户自己打的字")
        self.state["paste"] = 0
        self.state["enter"] = 0
        self.state["on_paste"] = lambda t: None
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste", 0), 0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent.get("tries", 0), 0)
        self.assertIn("输入框", ent.get("last_error", ""))

    def test_stuck_clears_after_input_emptied_and_retries_or_fails(self):
        self.queue("stuck-retry")
        self.state["on_paste"] = lambda t: self.state.__setitem__("screen", self.prompt_with(t))
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertTrue(ent.get("input_pending"))
        self.assertEqual(self.state.get("paste"), 1)
        # 用户清空输入框，但确认时间未到：还不能重投
        self.state["screen"] = self.prompt_with("")
        self.h.deliver_pass(confirm_sec=30)
        ent = self.h.inbox_read("a")[0]
        self.assertTrue(ent.get("input_pending"))
        self.assertEqual(self.state.get("paste"), 1)
        # 超过确认时间：清掉标记并按原次数重投
        def on_paste2(t):
            self.state["screen"] = self.prompt_with(t)
        self.state["on_paste"] = on_paste2
        self.state["on_enter"] = lambda n: self.state.__setitem__("screen", self.output_clear(""))
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertFalse(ent.get("input_pending"))
        self.assertFalse(ent.get("enter_stuck"))
        self.assertEqual(ent.get("tries"), 2)
        self.assertEqual(self.state.get("paste"), 2)
        self.assertEqual(ent["status"], "queued")
        # 次数用完：记失败，不再粘
        es = self.h.inbox_read("a")
        es[0].update(status="queued", tries=3, input_pending=True, enter_stuck=True,
                     enter_retries=1, sent_ts=time.time() - 100)
        self.h.inbox_write("a", es)
        self.state["screen"] = self.prompt_with("")
        pasted = self.state.get("paste")
        res = self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "failed")
        self.assertEqual(self.state.get("paste"), pasted)
        self.assertTrue(any(r[1] == "failed" for r in res), res)

    def test_slash_enter_swallowed_not_delivered_but_selection_ui_is(self):
        util.panel_secret(self.h.HOME)
        e = self.h.inbox_append("a", "我", "/model opus", extra=util.FROM_PANEL)
        self.state["on_paste"] = lambda t: self.state.__setitem__("screen", self.prompt_with(t))
        self.h.deliver_pass(confirm_sec=0)  # Enter 一直被吞
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertTrue(ent.get("input_pending"))
        self.assertEqual(self.state.get("enter"), 2)
        # 弹出选择界面：仍算送达
        self.h.inbox_write("a", [])
        self.h.inbox_append("a", "我", "/model opus", extra=util.FROM_PANEL)
        self.state["screen"] = self.prompt_with("")
        self.state["paste"] = 0
        self.state["enter"] = 0
        menu = "Do you want to choose a model?\n❯ 1. Opus\n  2. Sonnet"
        def on_paste2(t):
            self.state["screen"] = self.prompt_with(t)
        def on_enter2(n):
            self.state["screen"] = menu
        self.state["on_paste"] = on_paste2
        self.state["on_enter"] = on_enter2
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[-1]
        self.assertEqual(ent["status"], "delivered")
        self.assertTrue(ent.get("read"))
        self.assertEqual(self.state.get("paste"), 1)
        self.assertEqual(self.state.get("enter"), 1)

    def test_launch_fallback_default_is_20_seconds(self):
        self.queue("late-fallback")
        a = self.h.reg()["agents"]["a"]
        self.h._mark_launch("a", a, ts=time.time() - 5)
        self.state["screen"] = "still starting, no prompt\n"
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste", 0), 0)
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")
        self.h._mark_launch("a", a, ts=time.time() - 25)
        def on_paste(t):
            self.state["screen"] = self.output_clear(t)
        self.state["on_paste"] = on_paste
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste"), 1)


class ColorCaptureTest(unittest.TestCase):
    """从 tmux capture-pane 层造假数据，走真实的 _capture(name, history, color=True)。"""

    def setUp(self):
        self.tmp, env = util.isolated_env(HUB_DELIVERD_AUTO="0")
        self.saved = dict(os.environ)
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        run(self.h, "add", "a", "claude", "--model", "x", "--cwd", str(self.tmp))
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.state = {"screen": "", "color": "", "plain_calls": 0, "color_calls": 0,
                      "paste": 0, "enter": 0, "loaded": ""}
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None
        self.h.tmux = self._tmux

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def _res(self, out="", rc=0):
        return type("R", (), {"returncode": rc, "stdout": out, "stderr": ""})()

    def _tmux(self, *a, **k):
        if a and a[0] == "capture-pane":
            if self.state.get("on_capture"):
                self.state["on_capture"]()
            if "-e" in a:
                self.state["color_calls"] += 1
                self.state["last_color_args"] = a
                return self._res(self.state["color"])
            self.state["plain_calls"] += 1
            return self._res(self.state["screen"])
        if a and a[0] == "load-buffer":
            self.state["loaded"] = k.get("inp", "")
            return self._res()
        if a and a[0] == "paste-buffer":
            self.state["paste"] += 1
            if self.state.get("on_paste"):
                self.state["on_paste"](self.state.get("loaded", ""))
            return self._res()
        if a and a[0] == "send-keys" and a[-1] == "Enter":
            self.state["enter"] += 1
            if self.state.get("on_enter"):
                self.state["on_enter"](self.state["enter"])
            return self._res()
        return self._res()

    def _set(self, color):
        self.state["color"] = color
        self.state["screen"] = self.h._strip_ansi(color)

    def _queue(self, text="hello"):
        return self.h.inbox_append("a", "tester", text)

    def test_real_capture_uses_color_and_gray_suggestion_is_empty(self):
        # 真实 Claude 格式：ESC[39m❯ + 不换行空格 + ESC[38;5;240m灰色建议 + ESC[39m
        self._set("────\n\x1b[39m❯\u00a0\x1b[38;5;240m好的，继续推进 \x1b[39m\n────\n  ? for shortcuts")
        cap = self.h._capture_input("a", 0)
        self.assertIn("-e", self.state.get("last_color_args", ()))
        self.assertTrue(self.h._screen_input_is_empty(cap))
        self.assertFalse(self.h._screen_input_has_content(cap))
        def on_paste_gray(t):
            self._set("────\n\x1b[39m❯ " + t + "\n────")
        def on_enter_gray(n):
            self._set("────\n\x1b[39m❯ \n────\n" + self.state["loaded"])
        self.state["on_paste"] = on_paste_gray
        self.state["on_enter"] = on_enter_gray
        self._queue("给真人的消息")
        self.h.deliver_pass(confirm_sec=0)
        self.assertGreaterEqual(self.state["color_calls"], 1)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(self.state["paste"], 1)  # 灰建议=空，应该能投
        self.assertEqual(ent.get("tries"), 1)
        # 正常颜色用户输入才阻止投递，并写 last_error 原因
        self.h.inbox_write("a", [])
        self.state["paste"] = 0
        self._set("────\n\x1b[39m❯\u00a0\x1b[39m用户正在打字\x1b[39m\n────")
        self._queue("被用户输入挡住的消息")
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state["paste"], 0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertIn("输入框", ent.get("last_error", ""))

    def test_dim_and_each_word_dim_are_empty_but_one_normal_char_is_content(self):
        samples = [
            "────\n› \x1b[2mAsk Codex to do anything \x1b[0m\n────",
            "────\n› \x1b[2mPress \x1b[0m\x1b[2mEsc \x1b[0m\n────",
            "────\n\x1b[39m›\u00a0\x1b[90m灰色的字\x1b[39m\n────",
            "────\n❯ \x1b[38;5;232m灰\x1b[38;5;250m字\x1b[39m\n────",
            "────\n❯ \x1b[38;2;80;80;80m暗灰\x1b[39m\n────",
        ]
        for color in samples:
            with self.subTest(color=color):
                self._set(color)
                cap = self.h._capture_input("a", 0)
                self.assertTrue(self.h._screen_input_is_empty(cap), repr(color))
                self.assertFalse(self.h._screen_input_has_content(cap), repr(color))
        normal = [
            "────\n\x1b[39m❯\u00a0\x1b[38;5;240m灰色\x1b[39m正常字\x1b[39m\n────",
            "────\n❯ \x1b[38;5;251m浅灰\x1b[39m\n────",
            "────\n❯ \x1b[38;2;230;230;230m浅灰\x1b[39m\n────",
            "────\n❯ \x1b[38;2;80;120;80m彩色\x1b[39m\n────",
            "────\n❯ \x1b[39m默认色字\x1b[39m\n────",
        ]
        for color in normal:
            with self.subTest(normal=color):
                self._set(color)
                cap = self.h._capture_input("a", 0)
                self.assertFalse(self.h._screen_input_is_empty(cap), repr(color))
                self.assertTrue(self.h._screen_input_has_content(cap), repr(color))

    def test_first_enter_rechecks_after_paste_and_unrecognized_cli_still_presses(self):
        # 粘贴后出现确认框：不按第一次回车，留排队并记原因
        self._set("────\n\x1b[39m❯ \n────")
        def on_paste_dialog(t):
            self._set("Do you trust the files in this folder?\n❯ 1. No, exit\n  2. Yes, I trust this folder")
        self.state["on_paste"] = on_paste_dialog
        self._queue("after-paste-dialog")
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(self.state["enter"], 0)
        self.assertEqual(self.state["paste"], 1)
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("sent_ts"))
        self.assertIn("确认框", ent.get("last_error", ""))
        # 粘贴后输入框里不只有本条消息：不按，记原因
        self.h.inbox_write("a", [])
        self.state["paste"] = 0
        self.state["enter"] = 0
        self._set("────\n\x1b[39m❯ \n────")
        def on_paste_extra(t):
            self._set("────\n\x1b[39m❯ 用户自己打的字 " + t + "\n────")
        self.state["on_paste"] = on_paste_extra
        self._queue("after-paste-user-text")
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(self.state["enter"], 0)
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("sent_ts"))
        self.assertIn("输入框", ent.get("last_error", ""))
        # 认不出输入框的 CLI（无提示符）照旧按回车
        self.h.inbox_write("a", [])
        self.state["paste"] = 0
        self.state["enter"] = 0
        self._set("Antigravity CLI\nStarting session…\n")
        def on_paste_unrecognized(t):
            self._set("Antigravity CLI\nStarting session…\n")
        self.state["on_paste"] = on_paste_unrecognized
        self._queue("unrecognized-cli")
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(self.state["paste"], 1)
        self.assertEqual(self.state["enter"], 1)
        self.assertEqual(ent.get("tries"), 1)

    def test_slow_display_one_second_original_and_placeholder_press_once_paste_once(self):
        # 用假时钟模拟“粘贴 1 秒后才显示”：等待只拨快时钟，机器再忙结果也一样
        real = self.h.time
        class Clock:
            now = real.time()
            def time(self):
                self.now += 0.001
                return self.now
            def sleep(self, s):
                self.now += max(0.0, s)
            def __getattr__(self, k):
                return getattr(real, k)
        clock = self.h.time = Clock()
        self.addCleanup(setattr, real, "sleep", self._orig_sleep)
        self.addCleanup(setattr, self.h, "time", real)
        started = clock.now
        for kind in ("original", "placeholder"):
            with self.subTest(kind=kind):
                self.h.inbox_write("a", [])
                self.state.update({"paste": 0, "enter": 0, "loaded": ""})
                self.state["on_enter"] = None
                self.state["on_capture"] = None
                self._set("────\n\x1b[39m❯ \n────")
                pending = {}
                def on_paste(t):
                    pending["at"] = clock.now + 1.0
                    if kind == "original":
                        pending["color"] = "────\n\x1b[39m❯ " + t + "\n────"
                    else:
                        pending["color"] = "────\n\x1b[39m❯ [Pasted text #1 +1 lines]\n────"
                    def show():
                        if "color" in pending and clock.now >= pending["at"]:
                            self._set(pending["color"])
                            pending.pop("color", None)
                    self.state["on_capture"] = show
                def on_enter(n):
                    self._set("────\n\x1b[39m❯ \n────\n" + self.state["loaded"])
                self.state["on_paste"] = on_paste
                self.state["on_enter"] = on_enter
                self._queue("slow-display-" + kind)
                self.h.deliver_pass(confirm_sec=0)
                ent = self.h.inbox_read("a")[0]
                self.assertEqual(self.state["paste"], 1, kind)
                self.assertEqual(self.state["enter"], 1, kind)
                self.assertTrue(ent.get("sent_ts"))
                self.assertEqual(ent.get("tries"), 1)
                self.h.deliver_pass(confirm_sec=0)
                self.assertEqual(self.h.inbox_read("a")[0]["status"], "delivered")
                self.assertEqual(self.state["enter"], 1)
        self.assertGreaterEqual(clock.now - started, 2.0)  # 两种显示方式都真的等过 1 秒

    def test_history_quote_lines_are_not_active_input(self):
        # 真实格式样本（Claude / codex / ollama 底部活动输入框）
        claude = (
            "  历史回答\n"
            "> 历史引用第一行\n"
            "> 历史引用第二行\n"
            "\x1b[38;5;245m──────────────────────────────────────────── opus ─\n"
            "\x1b[39m❯\u00a0\x1b[38;5;240m好的，继续推进1.1.18\x1b[39m\n"
            "\x1b[38;5;245m──────────────────────────────────────────────────────\n"
            "\x1b[39m  \x1b[38;5;240m5h:\x1b[39m \x1b[32m8%\x1b[39m \x1b[38;5;240m(resets 14:10)\x1b[39m\n"
            "  \x1b[38;5;130m⏵⏵ auto mode on\x1b[39m\n"
        )
        codex = (
            "\x1b[2m  Worked for 6s • 8:04 AM\x1b[0m\n"
            "> 历史引用文本\n"
            "\x1b[38;2;128;128;128m──────────────────────────────────────────────────────\n"
            "\x1b[1m\x1b[39m›\x1b[0m \x1b[2mAsk Codex to do anything\x1b[0m\n"
            "\x1b[38;2;128;128;128m──────────────────────────────────────────────────────\n"
            "\x1b[39m  GPT-6-Luna medium · ~/demo-app/agenthub-library\n"
            "  ← for agents · ? for shortcuts\n"
        )
        ollama = (
            "  历史输出\n"
            "> 历史引用\n"
            "\x1b[38;5;244m────────────────────────────────────────── deepseek ─\n"
            "\x1b[38;5;248m❯\u00a0\n"
            "\x1b[38;5;244m──────────────────────────────────────────────────────\n"
            "\x1b[39m  \x1b[38;5;248mOllama $117.73/$300 (39%)\x1b[39m\n"
            "  \x1b[38;5;220m⏵⏵ auto mode on\x1b[39m\n"
        )
        for name, color, want in (("claude", claude, "好的，继续推进1.1.18"),
                                  ("codex", codex, "Ask Codex to do anything"),
                                  ("ollama", ollama, "")):
            with self.subTest(active=name):
                self._set(color)
                cap = self.h._capture_input("a", 0)
                self.assertEqual(self.h._screen_input_text(cap), want, name)
                self.assertTrue(self.h._screen_input_is_empty(cap), name)
        # 没有活动输入框，只有历史引用 > 行：不算输入框，不能一直挡住投递
        history_only = {
            "claude": "回答输出\n  更多输出\n> 历史引用第一行\n> 历史引用第二行\n",
            "codex": "Worked for 6s\n> quoted history\nmore output after quote\n",
            "ollama": "输出文本\n> 旧引用\n后续输出\n",
        }
        for name, color in history_only.items():
            with self.subTest(history=name):
                self._set(color)
                cap = self.h._capture_input("a", 0)
                self.assertIsNone(self.h._screen_input_text(cap), name)
                self.assertFalse(self.h._screen_input_has_content(cap), name)
        # 历史引用也不能挡住实际投递
        self._set("回答输出\n> 历史引用第一行\n> 历史引用第二行\n")
        def on_paste_ok(t):
            self._set("────\n\x1b[39m❯ " + t + "\n────")
        def on_enter_ok(n):
            self._set("────\n\x1b[39m❯ \n────\n" + self.state["loaded"])
        self.state["on_paste"] = on_paste_ok
        self.state["on_enter"] = on_enter_ok
        self.state["paste"] = 0
        self.state["enter"] = 0
        self._queue("after-history-quote")
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state["paste"], 1)
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")


class RecoveryInputTest(Delivery180Base):
    def _recovered_sending(self, text):
        e = self.queue(text)
        es = self.h.inbox_read("a")
        es[0].update(status="sending", sending_since=time.time() - 200,
                     sending_ts=time.time() - 200)
        self.h.inbox_write("a", es)
        return e

    def test_recovery_input_matches_full_or_suffix_only_presses_enter(self):
        for mode in ("full", "suffix"):
            with self.subTest(mode=mode):
                self.h.inbox_write("a", [])
                e = self._recovered_sending("恢复后只按回车-" + mode)
                full = self.h._paste_text(e)
                shown = full if mode == "full" else full[-30:]
                self.state["screen"] = self.prompt_with(shown)
                entered = {"paste": 0, "enter": 0}
                def on_paste(t):
                    entered["paste"] += 1
                def on_enter(n):
                    entered["enter"] += 1
                    self.state["screen"] = self.output_clear(full)
                self.state["on_paste"] = on_paste
                self.state["on_enter"] = on_enter
                self.h.deliver_pass(confirm_sec=0)
                ent = self.h.inbox_read("a")[0]
                self.assertEqual(entered["paste"], 0)
                self.assertEqual(entered["enter"], 1)
                self.assertTrue(ent.get("sent_ts"))
                self.assertEqual(ent.get("tries"), 1)
                self.assertNotEqual(ent.get("status"), "failed")
                # 第二轮看到输入框外短码后确认送达
                self.h.deliver_pass(confirm_sec=0)
                self.assertEqual(self.h.inbox_read("a")[0]["status"], "delivered")

    def test_recovery_placeholder_not_recognized_but_reason_is_recorded(self):
        e = self._recovered_sending("第一行\n第二行\n第三行")
        self.state["screen"] = self.prompt_with("[Pasted text #1 +3 lines]")
        self.state["on_paste"] = lambda t: None
        self.state["on_enter"] = lambda n: None
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(self.state.get("paste", 0), 0)
        self.assertEqual(self.state.get("enter", 0), 0)
        self.assertEqual(ent["status"], "queued")
        self.assertIn("占位符", ent.get("last_error", ""))


class SentRecoveryTest(Delivery180Base):
    def test_recovered_sent_message_still_in_input_retries_enter_without_repaste(self):
        e = self.queue("recovered")
        es = self.h.inbox_read("a")
        es[0].update(sent_ts=time.time(), tries=1)
        self.h.inbox_write("a", es)
        text = self.h._paste_text(e)
        self.state["screen"] = self.prompt_with(text)
        def on_enter(n):
            self.state["screen"] = self.output_clear(text)
        self.state["on_enter"] = on_enter
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "delivered")
        self.assertEqual(self.state.get("paste", 0), 0)  # 绝不重粘
        self.assertEqual(self.state.get("enter"), 1)    # 只补按一次回车
        self.assertEqual(ent.get("tries"), 1)

    def test_marker_only_in_input_is_not_marked_delivered(self):
        e = self.queue("still-input")
        es = self.h.inbox_read("a")
        es[0].update(sent_ts=time.time(), tries=1, input_pending=True, enter_stuck=True,
                     enter_retries=1)
        self.h.inbox_write("a", es)
        self.state["screen"] = self.prompt_with(self.h._paste_text(e))
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertFalse(ent.get("read"))
        self.assertEqual(self.state.get("paste", 0), 0)
        self.assertEqual(self.state.get("enter", 0), 0)


if __name__ == "__main__":
    unittest.main()
