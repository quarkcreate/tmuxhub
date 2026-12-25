"""新版 claude 输入框上边线带会话名：回复里有英文提问时，后面的消息不能一直排队。"""
import os
import unittest
from pathlib import Path

import util

HERE = Path(__file__).parent


class NamedInputBoxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = dict(os.environ)
        cls.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        cls.h = util.load_hub(env)

    @classmethod
    def tearDownClass(cls):
        os.environ.clear()
        os.environ.update(cls.old)
        util.safe_rmtree(cls.tmp)

    def test_question_in_reply_does_not_block_delivery(self):
        s = (HERE / "sample_claude_named_input.txt").read_text()
        self.assertTrue(self.h.hubstate.has_session_input(s))
        self.assertFalse(self.h._screen_has_blocking_dialog(s))
        self.assertTrue(self.h._screen_ready_prompt(s, "claude"))
        for name in ("res", "deepseek", "前端 一号", "a-b_c.d"):
            self.assertFalse(self.h._screen_has_blocking_dialog(s.replace(" res ", f" {name} ")), name)

    def test_real_dialogs_still_block(self):
        box = (HERE / "sample_claude_named_input.txt").read_text()
        n = 0
        for p in sorted(HERE.glob("sample_ask_*.txt")):
            if "denied" in p.name:
                continue
            s = p.read_text()
            self.assertTrue(self.h._screen_has_blocking_dialog(s), p.name)
            self.assertTrue(self.h._screen_has_blocking_dialog(box + s), p.name)  # 上面留着旧输入框也一样
            n += 1
        self.assertGreater(n, 5)

    def test_question_box_blocks_even_without_hook_state(self):
        # 提问框（AskUserQuestion）：钩子状态缺失时，排队的消息不能被填成答案
        for name in ("sample_ask_claude_question.txt", "sample_ask_claude_question_multi.txt"):
            s = (HERE / name).read_text()
            self.assertTrue(self.h._screen_has_blocking_dialog(s), name)
            self.assertEqual(self.h.hubstate.screen_status(s, "claude", None), "ask", name)
            self.assertEqual(self.h.hubstate.dialog_choice(s), "question", name)  # 认得是问卷，但不给“允许”
        done = (HERE / "sample_ask_claude_question.txt").read_text() + (HERE / "sample_claude_named_input.txt").read_text()
        self.assertFalse(self.h._screen_has_blocking_dialog(done))  # 答完了，下面又有输入框

    def test_interrupted_is_seen_under_a_named_rule(self):
        s = (HERE / "sample_claude_named_interrupted.txt").read_text()
        self.assertTrue(self.h.hubstate.just_interrupted(s))

    def test_prose_rule_is_not_an_input_box(self):
        for s in ("── 小结 ──\n❯ 引用\n没有下边线\n", "Would you like to continue?\n────────\n"):
            self.assertFalse(self.h.hubstate.has_session_input(s), s)


if __name__ == "__main__":
    unittest.main()
