"""1.1.20.2 投递：输入框里还没发出的字，不能被当成确认框、额度或登录提示；贴了没提交也不能无限重贴。

两条样本是长消息：折行后有一行正好以 allow 开头，曾经让消息卡在输入框里。
"""
import json
import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from test_v1118_delivery import Delivery180Base, run  # noqa: F401
import hubstate as H

_RAW = json.loads((Path(__file__).parent / "sample_unsent_messages.json").read_text())  # 两条原文
QA, RES = _RAW["qa"], _RAW["res"]
WORDS = ["Allow this", "Do you want to go?", "Would you like tea", "Trust me", "Proceed now", "Press enter to confirm",
         "是否继续", "请确认收到", "❯ 1. Yes", "> 1. Yes", "  2. No", "✻ Thinking… (3s · esc to interrupt)",
         "Invalid API key · Please run /login", "[hub] w 已退出", "─" * 40, "```"]


def wrap(text, cols):
    out = []
    for para in text.split("\n"):
        cur, n = "", 0
        for c in para:
            w = 2 if unicodedata.east_asian_width(c) in "WF" else 1
            if n + w > cols:
                out.append(cur)
                cur, n = "", 0
            cur, n = cur + c, n + w
        out.append(cur)
    return out


def box(text, cols=98, name="a"):
    ls = wrap(text, cols)
    return "\n".join(["⏺ 好了", "", "─" * 60 + f" {name} ─", "❯ " + ls[0], *["  " + l for l in ls[1:]], "─" * 64,
                      "  5h: 40% (resets 05:20) | 7d: 44% | Sonnet 5.6", "  ⏵⏵ auto mode on (shift+tab to cycle)"])


REAL = "─" * 60 + "\n Bash command\n\n touch a\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n Esc to cancel"


class ComposerTextTest(unittest.TestCase):
    def test_nothing_typed_in_the_box_counts(self):
        msgs = [QA, RES] + ["前文\n" + "\n".join([w] * 3) + "\n结尾" for w in WORDS] + ["\n".join(WORDS * 3)]
        for m in msgs:
            for cols in range(40, 161, 3):
                s = box(m, cols)
                self.assertTrue(H.has_session_input(s), (m[:20], cols))
                self.assertFalse(H.has_active_dialog(s) or H.has_active_prompt_hint(s) or H.unread_dialog(s), (m[:20], cols))
                self.assertFalse(H.needs_login(s, "claude"), (m[:20], cols))
                self.assertEqual(H.screen_status(s, "claude", lambda k, t: "esc to interrupt" in t), "idle", (m[:20], cols))

    def test_real_dialogs_are_still_dialogs(self):
        for s in (REAL, box("旧消息") + "\n" + REAL, "─" * 60 + "\n❯ 命令里写的\n" + "─" * 60 + "\n" + REAL,
                  "─" * 60 + "\n ❯ 1. Yes\n   2. No\n" + "─" * 60 + "\nEnter to confirm",
                  # codex 的命令可以顶格，伪造一个输入框也不能把下面的真选项藏掉
                  "  Would you like to run the following command?\n\n" + "─" * 60 + "\n❯ x\n" + "─" * 60 +
                  "\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n\n  Press enter to confirm or esc to cancel"):
            self.assertIsNone(H.composer_span(s.splitlines()), s)
            self.assertEqual(H.screen_status(s, "claude", None), "ask", s)


class DeliverTest(Delivery180Base):
    def setUp(self):
        super().setUp()
        self.sent, self.cols = [], 98
        self.state["screen"] = box("")

    def wire(self, stuck=False):
        def on_paste(t):
            self.typed = t
            self.state["screen"] = box(t, self.cols)

        def on_enter(_n):
            if not stuck:
                self.sent.append(self.typed)
                self.state["screen"] = "\n".join("❯ " + x for x in self.sent) + "\n" + box("", self.cols)
        self.state.update(on_paste=on_paste, on_enter=on_enter)

    def test_twenty_in_a_row_none_left_in_the_box(self):
        self.wire()
        texts = [QA, RES] + ["样本：\n" + w + "\n结尾" for w in WORDS] + ["短消息", "再来一条"]
        es = [self.queue(t) for t in texts]
        self.assertGreaterEqual(len(es), 20)
        for i in range(3 * len(es)):
            self.cols = 60 + i
            self.h.deliver_pass(confirm_sec=0)
        self.assertEqual([e["status"] for e in self.h.inbox_read("a")], ["delivered"] * len(es))
        self.assertEqual(self.state["paste"], len(es))  # 每条只贴一次
        for e, t in zip(es, self.sent):
            self.assertIn(self.h._marker(e), t)

    def test_survey_words_in_the_box_press_nothing(self):
        t = "How is Claude doing this session? (optional) 1: Bad 2: Fine 3: Good 0: Dismiss"
        self.assertTrue(self.h.survey_kind(t))
        self.assertEqual(self.h.survey_kind(H.blank_composer(box(t))), "")

    def dialog_after_paste(self):
        self.state["on_paste"] = lambda t: self.state.update(screen=REAL)

    def test_unsent_twice_stops_and_reports(self):
        told = []
        self.h.notify_now = lambda eid, project, text: told.append(text)
        self.queue("x")
        self.dialog_after_paste()
        for _ in range(6):
            self.state["screen"] = box("")
            self.h.deliver_pass(confirm_sec=0)
        e = self.h.inbox_read("a")[0]
        self.assertEqual((self.state["paste"], self.state.get("enter", 0), e["status"]), (2, 0, "failed"))
        self.assertIn("2 次都没能提交", e["last_error"])
        self.assertTrue(told or "没能提交" in str(self.h.inbox_read(self.h.reg().get("boss") or "")), told)

    def test_pasted_after_half_typed_text_is_never_lost(self):  # 短码停在输入框里，不能算送达
        e = self.queue("请把报告发我")
        full = self.h._paste_text(e)
        self.state["on_paste"] = lambda t: self.state.update(screen=box("我打到一半" + t))
        self.h.deliver_pass(confirm_sec=0)
        for _ in range(3):
            self.h.deliver_pass(confirm_sec=0)
            self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")
        self.assertEqual((self.state["paste"], self.state.get("enter", 0)), (1, 0))
        self.state["screen"] = box("")  # 用户清掉输入框：重贴并送出
        self.wire()
        for _ in range(3):
            self.h.deliver_pass(confirm_sec=0)
        self.assertEqual((self.sent, self.h.inbox_read("a")[0]["status"]), ([full], "delivered"))

    def test_sent_message_pulled_back_into_the_box_is_not_delivered(self):
        e = self.queue("x")
        self.wire()
        self.state["on_enter"] = lambda n: self.state.update(screen=box("改过的 " + self.typed))
        for _ in range(3):
            self.h.deliver_pass(confirm_sec=0)
        self.assertNotEqual(self.h.inbox_read("a")[0]["status"], "delivered", e)

    def test_submitted_by_hand_is_not_pasted_again(self):
        e = self.queue("x")
        self.dialog_after_paste()
        self.h.deliver_pass(confirm_sec=0)
        self.state["screen"] = "❯ " + self.h._paste_text(e) + "\n" + box("")
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual((self.state["paste"], self.h.inbox_read("a")[0]["status"]), (1, "delivered"))


if __name__ == "__main__":
    unittest.main()
