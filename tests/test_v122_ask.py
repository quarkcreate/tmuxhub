"""1.2.2 问卷框（AskUserQuestion）：认得但绝不给允许/代批；首页只留待确认卡片；
问卷按键原样转发；问卷不进看门狗、投递器不粘消息；普通确认框照旧。"""
import contextlib
import io
import json
import os
import subprocess
import time
import unittest
from pathlib import Path

import util

ROOT = util.ROOT
HERE = ROOT / "tests"
TIP = "这是问卷，请在下面的对话框里直接选"


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


Q_SINGLE = sample("claude_question")
Q_MULTI = sample("claude_question_multi")


class QuestionRecognizeTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.hs = util.load_module(ROOT / "hubstate.py", dict(os.environ))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_single_and_multi_question_are_question_not_permission(self):
        for name, text in (("single", Q_SINGLE), ("multi", Q_MULTI)):
            self.assertTrue(self.hs.question_dialog(text), name)
            self.assertEqual(self.hs.dialog_choice(text), "question", name)
            self.assertTrue(self.hs.unread_dialog(text) is False, name)
            self.assertFalse(self.hs.has_active_dialog(text), name)
            self.assertEqual(self.hs.screen_status(text, "claude", None), "ask", name)
        # 三题（标签栏更多）也是同一结构
        three = Q_MULTI.replace("Ask  Fruit   Color   Submit", "Ask  Fruit   Color   Size   Submit")
        self.assertTrue(self.hs.question_dialog(three))
        self.assertEqual(self.hs.dialog_choice(three), "question")

    def test_every_real_questionnaire_screen_is_recognized(self):
        # 真 Claude 2.1.358 抓屏：停在自己输入、多选、停在 Submit 和 Next、提交页、60/55/45 列窄窗口
        files = sorted(HERE.glob("sample_ask_claude_question*.txt"))
        self.assertGreaterEqual(len(files), 11)
        for f in files:
            with self.subTest(f=f.name):
                text = f.read_text()
                self.assertTrue(self.hs.question_dialog(text))
                self.assertEqual(self.hs.dialog_choice(text), "question")
                self.assertEqual(self.hs.screen_status(text, "claude", None), "ask")
                self.assertFalse(self.hs.question_dialog("⏺ 原文：\n```\n" + text + "\n```\n"))
                self.assertFalse(self.hs.question_dialog("\n".join("  " + l for l in text.splitlines())))
                self.assertFalse(self.hs.question_dialog(text + "\n──────\n❯ \n"))
        for f in HERE.glob("sample_*.txt"):  # 其他真实画面一个都不能被当成问卷
            if "claude_question" not in f.name:
                self.assertFalse(self.hs.question_dialog(f.read_text()), f.name)

    def test_footer_wrapped_at_any_width_is_recognized(self):
        """真机的每种页脚按 24 到 80 列折行都要认得；折行后夹了别的字就不认。"""
        import textwrap
        for f in sorted(HERE.glob("sample_ask_claude_question*.txt")):
            lines = f.read_text().rstrip("\n").splitlines()
            end = max(i for i, l in enumerate(lines[:-1]) if l.strip())
            start = end
            while lines[start - 1].strip():
                start -= 1
            foot = " ".join(l.strip() for l in lines[start:end + 1])
            for width in range(24, 81):
                wrapped = ["  " + x for x in textwrap.wrap(foot, width - 2, break_on_hyphens=False)]
                if len(wrapped) > 4:
                    continue
                with self.subTest(f=f.name, width=width):
                    self.assertTrue(self.hs.question_dialog("\n".join(lines[:start] + wrapped + lines[end + 1:])))
                    self.assertFalse(self.hs.question_dialog(
                        "\n".join(lines[:start] + wrapped + ["  别的内容"] + lines[end + 1:])))

    def test_real_permission_boxes_unchanged(self):
        for name in ("claude_trust", "codex", "agy", "claude_cut"):
            text = sample(name)
            self.assertFalse(self.hs.question_dialog(text), name)
            self.assertNotEqual(self.hs.dialog_choice(text), "question", name)

    def test_chat_copied_question_text_is_not_a_question(self):
        copies = [
            "⏺ 下面是问卷原文：\n```\n" + Q_SINGLE + "\n```\n",  # 代码块里
            "\n".join("  " + l for l in Q_SINGLE.splitlines()),  # 缩进聊天正文
            "\n".join(Q_SINGLE.splitlines()[:-1]),  # 少了底部 UI 横线
            Q_SINGLE + "\n──────\n❯ \n",  # 下面还有输入框
            "  Which fruit do you want?\n  ❯ 1. Apple\n    2. Pear\n"
            "  ↑/↓ to navigate · enter to select · esc to cancel\n",  # 只有题面/页脚
        ]
        for text in copies:
            self.assertFalse(self.hs.question_dialog(text), text[:60])
            self.assertNotEqual(self.hs.dialog_choice(text), "question", text[:60])
            choice = self.hs.dialog_choice(text)
            self.assertIn(choice, ("unreadable", "partial", "no_yes", "ok"))
            if choice == "ok":
                self.assertFalse(self.hs.dialog_top_known(text))  # 拿不准时也不能给允许
        # 普通权限框后面带一句问卷页脚，仍按原确认框处理
        perm = sample("claude_trust") + "\n  ↑/↓ to navigate · enter to select · esc to cancel\n"
        self.assertFalse(self.hs.question_dialog(perm))


class UIPendingQuestionTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(ROOT / "ui.py", dict(os.environ))
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "state").mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "agents.json").write_text(json.dumps({"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)}}}))
        self.ui.pane_pids = lambda: {"boss": 1}
        self.ui.cli_running = lambda n, p=None: True
        self.ui.agent_exited = lambda n: False
        self.screen_text = Q_SINGLE
        self.ui.screen = lambda n, h=0, fresh=False: self.screen_text
        self.keys = []

        def fake_tmux(*a, **k):
            if a and a[0] == "send-keys":
                self.keys.append(a[-1])
            return subprocess.CompletedProcess(a, 0, "", "")

        self.ui.tmux = fake_tmux

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_pending_question_no_allow_auto_and_refuses_approve(self):
        cfg = self.ui.hubconfig.load()
        cfg["auto_approve_low_risk"] = True
        self.ui.hubconfig.save(cfg)
        self.ui.sh = lambda *a, **k: (_ for _ in ()).throw(AssertionError("问卷不该查 ask-info"))
        real_approve = self.ui._panel_approve
        self.ui._panel_approve = lambda *a, **k: (_ for _ in ()).throw(AssertionError("问卷不该自动代批"))
        try:
            items = self.ui.pending_items()
        finally:
            self.ui._panel_approve = real_approve
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["name"], it["ask_choice"], it["action"], it["risk"]),
                         ("boss", "question", "question", "medium"))
        self.assertEqual(it["reason"], TIP)
        self.assertTrue(it["ask_text"].count("Which fruit") >= 1)
        # 面板允许路径对问卷只回提示，不给允许、不发任何键
        self.assertEqual(self.ui._panel_approve("boss", seen=it["ask_text"]), TIP)
        self.assertEqual(self.ui.action({"act": "approve", "name": "boss"}), TIP)
        self.assertEqual(self.keys, [])

    def test_every_real_questionnaire_screen_is_listed_without_allow(self):
        for f in sorted(HERE.glob("sample_ask_claude_question*.txt")):
            with self.subTest(f=f.name):
                self.screen_text = f.read_text()
                items = self.ui.pending_items()
                rows = items if isinstance(items, list) else items.get("items", [])
                self.assertEqual([x["ask_choice"] for x in rows], ["question"])
                self.ui.action({"act": "approve", "name": "boss"})
                self.assertEqual(self.keys, [])

    def test_question_keys_go_to_right_session_and_enter_does_not_move_cursor(self):
        self.screen_text = Q_SINGLE
        for key, expected in (("up", "Up"), ("down", "Down"), ("left", "Left"),
                              ("right", "Right"), ("enter", "Enter"), ("esc", "Escape")):
            self.keys.clear()
            msg = self.ui.action({"act": "key", "name": "boss", "key": key,
                                  "project": self.ui._project()})
            self.assertTrue(msg.startswith("已按"), key)
            self.assertEqual(self.keys, [expected], key)  # 回车就是回车，不会先按别的移动光标

    def test_state_keeps_question_session_as_waiting_even_if_hook_idle(self):
        self.ui.status = lambda *a, **k: ("idle", "空闲")
        self.ui.provider_config = lambda pid: {}
        self.ui.provider_key = lambda pid: ""
        self.ui.hubusage.query_balance = lambda *a, **k: {"available": False, "reason": "test"}
        self.ui.hubusage.status_usage = lambda *a, **k: {}
        st = self.ui.state()
        row = st["agents"][0]
        self.assertEqual(row["st"], "ask")
        self.assertEqual(row["ask_choice"], "question")
        self.assertIn("Which fruit", row["ask_text"])
        self.assertTrue(row["status_label"])


class HubQuestionTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        (self.tmp / "backup").mkdir(exist_ok=True)
        (self.tmp / "tmp").mkdir(exist_ok=True)
        self.h = util.load_hub(dict(os.environ))
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "model": "x", "cwd": str(self.tmp)}}})
        self.keys = []
        self.screen_text = Q_SINGLE

        def fake_tmux(*a, **k):
            if a and a[0] == "send-keys":
                self.keys.append(a[-1])
            return subprocess.CompletedProcess(a, 0, "", "")

        self.h.tmux = fake_tmux
        self.h._cli_exited = lambda n: False
        self.h._capture = lambda n, history=0: self.screen_text

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_approve_suggestion_cmd_approve_and_ask_info_refuse_question(self):
        self.assertEqual(self.h._screen_ask_info("boss"), "")  # 不算卡在权限确认框
        self.assertTrue(self.h._screen_has_blocking_dialog(Q_SINGLE))  # 投递仍然会被拦住
        sug = self.h.approve_suggestion("boss", screen=Q_SINGLE)
        self.assertEqual((sug["action"], sug["reason"]), ("ask_user", TIP))
        with self.assertRaises(SystemExit) as cm:
            self.h.CMDS["approve"](["boss", "--force"])
        self.assertIn(TIP, str(cm.exception))
        self.assertEqual(self.keys, [])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.CMDS["ask-info"](["boss"])
        info = json.loads(out.getvalue())
        self.assertEqual((info["action"], info["reason"]), ("ask_user", TIP))

    def test_watchdog_skips_question_but_still_reports_permission_box(self):
        env = dict(os.environ, HUB_WATCHDOG="1")
        os.environ["HUB_WATCHDOG"] = "1"
        h = util.load_hub(env)
        h.save(h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "model": "x", "cwd": str(self.tmp)},
            "worker": {"kind": "claude", "model": "x", "cwd": str(self.tmp)}}})
        h.save(h.TASKS, {"next": 1, "items": []})
        cfg = h.hubconfig.load()
        cfg.update({"watchdog": True, "watchdog_recover_boss": False})
        h.hubconfig.save(cfg)
        h.inbox = {}
        h.deliver = lambda to, msg, sender=None: h.inbox_append(to, sender or h.current_sender(), msg)
        h.pane_pids = lambda: {"boss": 1, "worker": 2}
        h.cli_running = lambda n, p=None: True
        h.detect_status = lambda n, a, p=None: ("ask", "等你确认", "screen") if n == "worker" else ("idle", "空闲", "screen")
        screen = {"text": Q_SINGLE}
        h._capture = lambda n, history=0: screen["text"]
        h._cli_exited = lambda n: False
        now = time.time()
        h._watchdog_tick(now=now)
        self.assertFalse(any("卡在确认框" in e["text"] for e in h.inbox_read("boss")))
        screen["text"] = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nenter to confirm"
        h._watchdog_tick(now=now + 5)
        self.assertEqual(sum("卡在确认框" in e["text"] for e in h.inbox_read("boss")), 1)

    def test_deliverer_never_pastes_into_question(self):
        self.h.CMDS["add"](["a", "claude", "--model", "x", "--cwd", str(self.tmp)])
        self.h.inbox_append("a", "boss", "hello")
        sent = []
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")  # hook 说空闲也不能粘
        self.h._capture = lambda n, history=0: Q_MULTI
        self.h.tmux = lambda *a, **k: sent.append(a) or subprocess.CompletedProcess(a, 0, "", "")
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(any(a and a[0] in ("paste-buffer", "load-buffer", "send-keys") for a in sent), sent)
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")


if __name__ == "__main__":
    unittest.main()
