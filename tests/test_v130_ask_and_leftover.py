"""#1.3.0 两个现场问题：确认框按掉后命令还在跑，面板假报“卡在确认框”；出错停下后消息留在输入框里没人按回车。"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import util

HERE = Path(__file__).parent
RUNNING = (HERE / "sample_claude_running_after_ask.txt").read_text()  # 真实屏幕，内容换成假的
RULE = "─" * 80
# 真有确认框，但选项是面板没见过的写法；框出现时 Claude 会收起输入框
UNKNOWN_BOX = f"""⏺ 先跑一遍检查。

⏺ Bash(echo 示例命令一)
  ⎿  Running… (12s)

{RULE}
 Pick a mode for this step

   echo 示例命令二

 ❯ Fast lane
   Slow lane

 Tab to switch
"""


class StaleAsk(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ask130-"))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.h = util.load_module(util.ROOT / "hubstate.py")
        self.now = time.time()

    def detect(self, screen, age, state="ask"):
        (self.tmp / "a.json").write_text(json.dumps(
            {"state": state, "since": self.now - age, "detail": "permission_prompt: x"}))
        return self.h.detect("a", "claude", True, True, lambda h: screen, lambda *a, **k: False, self.tmp, now=self.now)[0]

    def test_box_answered_and_command_still_running_is_busy(self):
        for age in (1, 20, 150, 3600):
            self.assertEqual(self.detect(RUNNING, age), "busy", age)

    def test_running_with_text_in_input_is_busy(self):
        for typed in ("Press up to edit queued messages", "Do you want to proceed?"):
            self.assertEqual(self.detect(RUNNING.replace("❯ \n", f"❯ {typed}\n"), 60), "busy", typed)

    def test_unreadable_real_box_still_asks(self):
        for age in (1, 60):
            self.assertEqual(self.detect(UNKNOWN_BOX, age), "ask")
        self.assertFalse(self.h.running_without_dialog(UNKNOWN_BOX))
        self.assertEqual(self.h.dialog_choice(UNKNOWN_BOX), "unreadable")

    def test_readable_box_while_another_command_runs_still_asks(self):
        for name in ("sample_ask_claude_long.txt", "sample_ask_ollama.txt", "sample_ask_claude_question.txt",
                     "sample_ask_claude_trust.txt"):
            box = (HERE / name).read_text()
            top = RUNNING.split("────")[0]
            for s in (box, top + box):
                self.assertFalse(self.h.running_without_dialog(s), name)
                self.assertEqual(self.detect(s, 60), "ask", name)

    def test_manual_mode_never_looks_idle_while_running(self):
        """手动确认模式的底栏是 ⏸；转圈词带重音、几个词，甚至一时没画出来，都不能判成空闲。"""
        base = RUNNING.replace("⏵⏵ auto mode on", "⏸ manual mode on")
        for word in ("Razzmatazzing", "Sautéing", "Flambéing", "Running command"):
            s = base.replace("Razzmatazzing", word)
            self.assertTrue(self.h.has_busy_status(s.replace("esc to interrupt", "")), word)
        gone = "\n".join(l for l in base.splitlines() if "Razz" not in l)
        for state in ("ask", "busy"):
            for s in (base, gone):
                for age in (1, 20, 150):
                    self.assertEqual(self.detect(s, age, state), "busy", (state, age))
        done = gone.replace(" · esc to interrupt", "").replace("Running…", "done").replace("Waiting…", "done")
        self.assertEqual(self.detect(done, 60, "busy"), "idle", "真跑完了要能回到空闲")
        self.assertFalse(self.h.has_busy_status("· Run it again when ready…\n\n❯ \n"))

    def test_no_running_sign_keeps_asking(self):
        s = "\n".join(l for l in RUNNING.splitlines() if "Running" not in l and "Razz" not in l and "⏵⏵" not in l)
        self.assertFalse(self.h.running_without_dialog(s))

    def test_box_text_never_contains_input_or_status_bar(self):
        got = self.h.dialog_text(UNKNOWN_BOX)
        self.assertIn("Pick a mode", got)
        self.assertIn("Slow lane", got)
        self.assertNotIn("Running", got, "框上面的聊天不算框的内容")
        self.assertEqual(self.h.dialog_text(RUNNING), "")
        with_bar = UNKNOWN_BOX + "  ⏵⏵ auto mode on · esc to interrupt\n"
        self.assertNotIn("auto mode", self.h.dialog_text(with_bar))


class PanelRow(unittest.TestCase):
    """面板接口：现场那种屏幕不给确认区；真有看不懂的框仍然提示。"""

    def row(self, screen):
        root, env = util.isolated_root()
        self.addCleanup(util.safe_rmtree, root)
        ui = util.load_module(util.ROOT / "ui.py", env)
        home = ui._home()
        (home / "state").mkdir(parents=True, exist_ok=True)
        (home / "state/w.json").write_text(json.dumps(
            {"state": "ask", "since": time.time() - 150, "detail": "permission_prompt: x"}))
        ui.screen = lambda *a, **k: screen
        st, _ = ui.status("w", True, True, "claude")
        return st, ui._ask_choice(screen, "w")

    def test_panel(self):
        self.assertEqual(self.row(RUNNING)[0], "busy")
        self.assertEqual(self.row(UNKNOWN_BOX), ("ask", "unreadable"))


class Leftover(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_env()
        self.addCleanup(util.safe_rmtree, self.root)
        self.hub = util.load_hub(env)
        self.now = time.time()
        self.state, self.keys = "idle", []
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "inbox").mkdir(exist_ok=True)
        (self.root / "agents.json").write_text(json.dumps({"boss": None, "agents": {"w": {"kind": "claude"}}}))
        h = self.hub
        h.pane_pids = lambda: {"w": 1}
        h.cli_running = lambda *a: True
        h.detect_status = lambda *a: (self.state, "", "")
        h._capture = lambda name, history=0: self.screen

        def tmux(*a, **k):
            if a and a[0] == "send-keys":
                self.keys.append(a[-1])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        h.tmux = tmux
        self.msg = "请按下面写：\n1. 第一条\n2. 第二条\n3. 第三条"
        h.inbox_append("w", "hq/opus", self.msg)
        p = h._inbox_path("w")
        self.e = json.loads(p.read_text())
        # 真实顺序（2026-12-24 正式环境的钩子记录）：排队的消息在按下回车那一秒也会记一条 UserPromptSubmit
        self.hook("idle", "Stop", self.now - 700)
        self.hook("busy", "UserPromptSubmit", self.now - 600)  # 这一回合十分钟前开始
        self.hook("busy", "PreToolUse", self.now - 590)
        self.hook("busy", "UserPromptSubmit", self.now - 300)  # 消息是途中排进去的
        self.e.update(status="delivered", read=True, sent_ts=self.now - 300)
        p.write_text(json.dumps(self.e, ensure_ascii=False) + "\n")
        self.box("")
        self.hook("busy", "PreToolUse")

    def hook(self, state, event, at=None):
        (self.root / "state/w.json").write_text(json.dumps({"state": state, "since": self.now, "detail": ""}))
        with open(self.root / "state/w.events.jsonl", "a") as f:
            f.write(json.dumps({"t": int(at or self.now), "event": event, "state": state}) + "\n")

    def box(self, text):
        body = "\n  ".join(text.split("\n"))
        self.screen = f"⏺ API Error: Connection error\n\n{'─' * 60} w ─\n❯ {body}\n{RULE}\n  ⏵⏵ auto mode on\n"

    def step(self, sec=2):
        """过几秒，跑一轮投递。"""
        self.now += sec
        real, self.hub.time.time = self.hub.time.time, lambda: self.now
        try:
            self.hub.deliver_pass(notify=False)
        finally:
            self.hub.time.time = real
        return self.keys

    def fail_with(self, text, before=""):
        """会话正忙 -> 接口出错停下 -> Claude 把排队的消息退回输入框。"""
        self.box(before)
        self.hook("busy", "PreToolUse")
        self.step()
        self.now += 1
        self.hook("off", "StopFailure")
        self.box(text)
        return self.step()

    FOLDED = "[Pasted text #1 +4 lines]"

    def test_folded_message_gets_one_enter(self):
        self.assertEqual(self.fail_with(self.FOLDED), ["Enter"])
        self.assertEqual(self.step(), ["Enter"], "一分钟内不连着按")
        self.assertIn("已补按回车", (self.root / "log/messages.log").read_text())

    def test_message_comes_back_a_moment_later(self):
        self.assertEqual(self.fail_with(""), [])
        self.box(self.FOLDED)
        self.assertEqual(self.step(), ["Enter"])

    def test_unfolded_and_combined_messages(self):
        self.assertEqual(self.fail_with(self.hub._paste_text(self.e)), ["Enter"])
        two = dict(self.e, id="zz9", text="第二条消息")
        got = self.hub._leftover_entries(self.screen.replace("\n" + RULE, " " + self.hub._paste_text(two) + "\n" + RULE),
                                         [two, self.e])
        self.assertEqual({x["id"] for x in got}, {self.e["id"], "zz9"})

    def test_never_touches_what_the_user_typed(self):
        for t in ("我自己写的话", "[Pasted text #1 +4 lines] 再加一句", "[Pasted text #1 +9 lines]", "[Pasted text #1]",
                  self.hub._paste_text(self.e) + " 顺便"):
            self.assertEqual(self.fail_with(t), [], t)
            self.hook("busy", "UserPromptSubmit")

    def test_user_paste_with_same_line_count(self):
        """行数碰巧和我们的消息一样，光看占位符分不出来：靠“什么时候出现”分。"""
        self.assertEqual(self.fail_with(self.FOLDED, before=self.FOLDED), [], "出错前就在框里，是用户的草稿")
        self.assertEqual(self.step(20), [])
        self.hook("busy", "UserPromptSubmit")
        self.assertEqual(self.fail_with(""), [])
        self.now += 40
        self.box(self.FOLDED)  # 出错过后好一会儿才贴的
        self.assertEqual(self.step(), [])
        self.assertEqual(self.step(), [])

    def test_changed_once_is_never_sent(self):
        self.state = "busy"
        self.fail_with(self.FOLDED)
        self.state = "idle"
        self.box(self.FOLDED + " 改一下")
        self.step()
        self.box(self.FOLDED)
        self.assertEqual(self.step(), [])

    def test_old_message_recalled_after_a_later_turn(self):
        """出过错，后来又正常干完一轮，用户按上箭头调出旧消息：不许自动再发。"""
        self.fail_with("")
        self.hook("busy", "UserPromptSubmit")
        self.step()
        self.hook("idle", "Stop")
        self.box(self.hub._paste_text(self.e))
        for _ in range(3):
            self.assertEqual(self.step(), [])

    def test_agy_long_message_shows_only_the_tail(self):
        """agy 放不下长消息时第一行写“↑ 5 more lines”（2026-12-24 真机画面的样子），短码和后半段对得上才按回车。"""
        e = dict(self.e, text="开头几行看不见。" * 20 + "中间也有一段：/tmp/a/b.py，要你独立的看法。"
                              + "每条写文件和行号，最后一句写能发或不能发")
        full = self.hub._paste_text(e)
        tail = full[-60:]
        def screen(first, body):
            return (f"⏺ 上一轮的回答\n\n{RULE}\n> {first}\n  {body[:30]}\n  {body[30:]}\n{RULE}\n"
                    "                              auto · Gemini Helium · medium\n")
        ok = lambda s: self.hub._screen_input_matches_entry(s, e)
        self.assertTrue(ok(screen("↑ 5 more lines", tail)))
        self.assertTrue(ok(screen("↑ 1 more line", tail)))
        self.assertFalse(ok(screen("↑ 5 more lines", tail + " 再加一句")), "后面有用户的字")
        self.assertFalse(ok(screen("↑ 5 more lines", "用户的字" + tail[4:])), "中间被改过")
        self.assertFalse(ok(screen("↑ 5 more lines", tail[:-12])), "没有短码")

    def test_message_already_taken_by_the_model(self):
        """不是出错那一回合排队的消息：模型早收下了，框里再出现只能是用户按上箭头调出来的。"""
        self.hook("idle", "Stop", self.now - 210)
        self.hook("busy", "UserPromptSubmit", self.now - 200)  # 消息之后又开了新回合
        self.assertEqual(self.fail_with(self.hub._paste_text(self.e)), [])

    def test_message_that_opened_the_turn(self):
        (self.root / "state/w.events.jsonl").unlink()
        self.hook("idle", "Stop", self.now - 310)
        self.hook("busy", "UserPromptSubmit", self.now - 300)  # 就是这条消息开的回合
        self.assertEqual(self.fail_with(self.FOLDED), [])

    def test_no_look_before_the_failure_means_no_enter(self):
        self.hook("off", "StopFailure")  # 投递器刚启动，出错前没看过
        self.box(self.FOLDED)
        self.assertEqual(self.step(), [])

    def test_only_when_idle_after_an_api_failure(self):
        for st in ("busy", "ask", "quota", "off"):
            self.state = st
            self.assertEqual(self.fail_with(self.FOLDED), [], st)
            self.hook("busy", "UserPromptSubmit")
        self.state = "idle"
        self.box("")
        self.step()
        self.hook("idle", "Stop")  # 正常停下，或用户按 Esc 打断
        self.box(self.FOLDED)
        self.assertEqual(self.step(), [])

    def test_gives_up_after_three_times(self):
        self.fail_with(self.FOLDED)
        for i in range(6):
            self.step(61)
        self.assertEqual(self.keys, ["Enter"] * 3)

    def test_no_extra_capture_normally(self):
        self.hook("idle", "Stop")
        n = []
        self.hub._capture = lambda name, history=0: n.append(1) or self.screen
        self.step()
        self.assertEqual(n, [])


if __name__ == "__main__":
    unittest.main()
