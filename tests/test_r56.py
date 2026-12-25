import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import util


class StaleStateRecheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="state56-"))
        self.h = util.load_module(util.ROOT / "hubstate.py")
        self.now = time.time()

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def detect(self, state, screen, age=20):
        (self.tmp / "a.json").write_text(json.dumps(
            {"state": state, "since": self.now - age, "detail": ""}))
        return self.h.detect("a", "claude", True, True, lambda h: screen,
                             lambda *a, **k: False, self.tmp, now=self.now)

    def test_rejected_prompt_with_idle_screen_becomes_idle(self):
        screen = """⏺ 已拒绝
Interrupted · What should Claude do instead?

❯
────────────────────────────────
  ⏵⏵ don't ask on (shift+tab to cycle)"""
        self.assertEqual(self.detect("ask", screen)[0], "idle")

    def test_permission_and_trust_prompts_stay_ask(self):
        permission = """Do you want to proceed?
❯ 1. Yes
  2. No
enter to confirm"""
        trust = """Do you trust the files in this folder?
❯ 1. No, exit
  2. Yes, I trust this folder"""
        self.assertEqual(self.detect("ask", permission)[0], "ask")
        self.assertEqual(self.detect("ask", trust)[0], "ask")

    def test_long_output_without_prompt_stays_ask(self):
        screen = "\n".join(f"输出行 {i}" for i in range(80)) + "\n(没有输入框)"
        self.assertEqual(self.detect("ask", screen)[0], "ask")

    def test_esc_busy_with_idle_screen_becomes_idle(self):
        screen = "Interrupted · What should Claude do instead?\n\n❯ \n"
        self.assertEqual(self.detect("busy", screen)[0], "idle")

    def test_stale_ask_with_deepseek_style_empty_prompt_becomes_idle(self):
        # Synthetic DeepSeek-compatible prompt sample: the previous ask hook is stale,
        # while the live screen has already returned to its empty input prompt.
        screen = "上一条回复已结束。\n> \n"
        self.assertEqual(self.detect("ask", screen)[0], "idle")

    def test_stale_ask_real_screen_description_with_status_notices_becomes_idle(self):
        # Real DS screen captured by pm (see fixture header); direct tmux
        # capture is unavailable in this sandbox (see fixture header).
        screen = (Path(__file__).with_name("sample_ds_stale_ask_screen.txt")
                  .read_text().splitlines())
        screen = "\n".join(line for line in screen if not line.startswith("#"))
        self.assertEqual(self.detect("ask", screen, age=23 * 3600)[0], "idle")

    def test_stale_ask_with_real_confirmation_features_stays_ask(self):
        real = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nEnter to confirm\n────\n❯ \n────"
        quoted = "Earlier output quoted: ‘Do you want to proceed? Press Enter to confirm’\n────\n❯ \n────"
        self.assertEqual(self.detect("ask", real, age=23 * 3600)[0], "ask")
        self.assertEqual(self.detect("ask", quoted, age=23 * 3600)[0], "idle")

    def test_quoted_busy_and_confirm_terms_do_not_block_idle_screen(self):
        screen = ("Transcript: ‘Esc to cancel’ and ‘Working…’ were examples, not current status.\n"
                  "Quote: \"Do you want to proceed? Enter to confirm\"\n"
                  "```text\nThinking…\n❯ 1. Yes\nDo you want to proceed?\nEsc to cancel\n```\n"
                  "────\n❯ \n────\n  5h: 80% | ctx 12%")
        self.assertEqual(self.detect("busy", screen, age=23 * 3600)[0], "idle")

    def test_actual_busy_status_rows_still_mark_busy(self):
        rows = (
            "• Working (3s • esc to interrupt)",  # Codex
            "✻ Thinking… (3s · esc to interrupt)",  # Claude
            "… (3s · esc to interrupt)",  # spinner-only Ollama/DS variant
        )
        for row in rows:
            with self.subTest(row=row):
                self.assertEqual(self.h.screen_status(row, "codex", lambda *a: False), "busy")

    def test_codex_idle_prompt_with_busy_words_in_explanation_is_idle(self):
        screen = "• The old quote said Esc to cancel and Working; this is only an explanation.\n> "
        self.assertEqual(self.h.screen_status(screen, "codex", lambda *a: False), "idle")

    def test_busy_word_mentions_and_indented_tool_output_are_not_status_rows(self):
        rows = (
            "• Working is the word I used above, not a status row",
            "- Thinking… (3s · esc to interrupt)",
            "  • Working (3s • esc to interrupt)",
            "⎿  Working (3s • esc to interrupt)",
            "│ ✻ Thinking… (3s · esc to interrupt)",
            "刚才有一行写着 Working 和 Esc to cancel",
        )
        for row in rows:
            with self.subTest(row=row):
                self.assertFalse(self.h.has_busy_status(row))

    def test_real_pm_and_ds_bottom_status_bars_mark_busy(self):
        for fixture, kind in (("sample_pm_busy_real_screen.txt", "claude"),
                              ("sample_ds_bar_real_screen.txt", "ollama")):
            screen = (Path(__file__).with_name(fixture).read_text()
                      .split("\n", 1)[1])  # drop fixture provenance comment
            with self.subTest(fixture=fixture):
                self.assertEqual(self.h.screen_status(screen, kind, lambda *a: False), "busy")

    def test_spinner_busy_variants_without_timer_or_with_token_count(self):
        rows = (
            "✳ Pondering…",
            "✳ Thinking…",
            "✻ Cogitating… (12s · ↓ 300 tokens · esc to interrupt)",
        )
        for row in rows:
            with self.subTest(row=row):
                self.assertTrue(self.h.has_busy_status(row))

    def test_busy_with_esc_hint_stays_busy(self):
        screen = "✻ Thinking… (4s · esc to interrupt)\n❯ "
        self.assertEqual(self.detect("busy", screen)[0], "busy")

    def test_real_idle_statusline_and_history_words(self):
        real = """⏺ Bash(hub rm nobody-zz)
  ⎿  Interrupted · What should Claude do instead?
──────────────────────────────────────────────────────────── reviewer ─
❯ 
────────────────────────────────────────────────────────────────
  5h: 18% (resets 13:50) | 7d: 70% (resets 四 12:00) | Sonnet 5.5 | work dir | ctx 14%
  ⏵⏵ auto mode on (shift+tab to cycle)"""
        self.assertEqual(self.detect("ask", real)[0], "idle")
        history = "引用历史确认措辞：是否继续、确定要这样做吗\n普通输出\n❯ \n  5h: 18% | ctx 14%"
        self.assertEqual(self.detect("ask", history)[0], "idle")
        focus = "输出\n❯ \ntmux focus-events 提示"
        self.assertEqual(self.detect("ask", focus)[0], "idle")

    def test_busy_and_confirm_above_prompt_not_idle(self):
        thinking = "✻ Thinking… (15s · esc to interrupt)\n────\n❯ \n────\n  ⏵⏵ accept edits on (shift+tab to cycle)"
        working = "• Working (15s • esc to interrupt)\n────\n❯ \n────\nOpus 4.6 | ctx 42% | 5h: 75%"
        confirm = "Do you want to run this tool?\n────\n❯ \n────"
        for screen in (thinking, working):  # 输入框在、又明写着在跑：框已经按掉了（1.3.0）
            self.assertEqual(self.detect("ask", screen)[0], "busy", screen)
        self.assertEqual(self.detect("ask", confirm)[0], "ask", confirm)

    def test_shortcuts_custom_status_and_confirmation_quote_are_idle(self):
        shortcuts = "输出\n────\n❯ \n  ? for shortcuts"
        path_status = "输出\n────\n❯ \n  ~/demo-app/agenthub (main)"
        quoted_confirm = "历史里说：是否继续、确定要这样做吗\n────\n❯ \n  5h: 18% | ctx 14%"
        for screen in (shortcuts, path_status):
            self.assertEqual(self.detect("ask", screen)[0], "idle", screen)
        self.assertEqual(self.detect("ask", quoted_confirm)[0], "idle", quoted_confirm)

    def test_custom_prompts_after_empty_prompt_stay_ask(self):
        askq = """Which database should we use?
❯ 
Enter to select · Arrow keys to navigate"""
        ascii_opt = """❯ 
────────
Run tool command?
> 1. Run once
  2. Cancel
Press Enter to select"""
        yn = """❯ 
Deploying...
Delete all tables? [y/N]: """
        for screen in (askq, ascii_opt, yn):
            self.assertEqual(self.detect("ask", screen)[0], "ask", screen)

    def test_fresh_ask_still_hook(self):
        screen = "Interrupted · What should Claude do instead?\n\n❯ \n"
        self.assertEqual(self.detect("ask", screen, age=3)[0], "ask")

    def test_numbered_option_cursor_is_not_idle(self):
        screen = "❯ 1. Something\n❯ "
        self.assertEqual(self.detect("ask", screen)[0], "ask")

    def test_strict_dialog_requires_adjacent_hint_and_active_options(self):
        real = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nenter to confirm"
        self.assertTrue(self.h.has_active_dialog(real))
        self.assertEqual(self.h.screen_status(real, "claude", lambda *a: False), "ask")
        hint_after = "❯ 1. Yes\n  2. No\nDo you want to proceed?"
        self.assertTrue(self.h.has_active_dialog(hint_after))
        bad = [
            "```text\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n```",
            "~~~\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n~~~",
            "> Do you want to proceed?\n> ❯ 1. Yes\n> 2. No",
            "“Do you want to proceed?”\n“❯ 1. Yes”",
            "'Do you want to proceed?'\n'  ❯ 1. Yes'",
            "│ Do you want to proceed?\n│ ❯ 1. Yes\n│ 2. No",
            "⏺ Do you want to proceed?\n⎿ ❯ 1. Yes\n⎿ 2. No",
            "Do you want to proceed?\n这里是普通输出，不是提示\n❯ 1. Yes\n  2. No",
            "Do you want to proceed?\n1. Yes\n2. No",
            "Which option?\n❯ 1. Yes\n  2. No",
        ]
        for screen in bad:
            with self.subTest(screen=screen):
                self.assertFalse(self.h.has_active_dialog(screen), screen)
                self.assertEqual(self.h.screen_status(screen, "claude", lambda *a: False),
                                 "idle", screen)

    def test_fenced_dialog_sample_does_not_block_idle_or_stale_ask(self):
        screen = ("输出如下：\n```text\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n```\n"
                  "────\n❯ \n────\n  5h: 80% | ctx 12%")
        self.assertEqual(self.h.screen_status(screen, "claude", lambda *a: False), "idle")
        self.assertEqual(self.detect("ask", screen, age=23 * 3600)[0], "idle")


if __name__ == "__main__":
    unittest.main()
