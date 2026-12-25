"""1.1.20 界面修复后端逻辑：
1 确认框看不到开头时从滚动历史取完整内容（真 claude haiku 隔离 tmux 80x25 已确认滚动历史拿得到开头）；
  只有拿到完整开头、用户看过完整内容、回车前重读还是同一个框才按，且只选“只允许这一次”。
4 认不出选项的确认框也要进待确认列表（不给允许）。
"""
import json
import os
import pathlib
import sys
import tempfile
import unittest

import util

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import hubstate as hs


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


def cut_screen():
    return sample("claude_cut")


def full_history_for_cut():
    """真 claude 80x25 的框比屏幕高：滚动历史里框顶到可见第一行正好是“↑ N more lines”的 N 行。"""
    vis = cut_screen()
    prefix = [
        "─" * 80,
        " Bash command",
        " Create out directory and 15 empty step files",
        "",
        "╌" * 80,
        " │ mkdir -p out && \\",
    ] + [f" │ touch out/step-{i}.txt && \\" for i in range(1, 9)]  # 正好 14 行
    return "\n".join(prefix) + "\n" + vis


def full_history_no_marker():
    return full_history_for_cut().replace(" ↑ 14 more lines\n", "")


class DialogHistoryTest(unittest.TestCase):
    def test_real_claude_scrollback_gives_complete_command(self):
        vis = cut_screen()
        self.assertEqual(hs.dialog_choice(vis), "partial")
        disp, raw = hs.dialog_history(vis, full_history_for_cut())
        self.assertTrue(disp and raw)
        self.assertIn("mkdir -p out", disp)
        self.assertIn("touch out/step-1.txt", disp)
        self.assertIn("touch out/step-15.txt", disp)
        self.assertIn("Do you want to proceed?", disp)
        self.assertNotIn("↑ 14 more lines", disp)
        self.assertNotIn("↑ 14 more lines", raw)
        self.assertTrue(raw.startswith("─" * 80))
        self.assertNotIn("准备执行", disp)
        # 拼出来的完整框可以正常判断“只允许这一次”
        self.assertEqual(hs.dialog_choice(raw), "ok")
        self.assertEqual(hs.dialog_text(raw), disp)

    def test_real_80x25_capture(self):
        vis, hist = sample("claude_hist_vis").rstrip(), sample("claude_hist_full").rstrip()  # 真 claude，24 行命令
        self.assertEqual(hs.dialog_choice(vis), "partial")
        disp, raw = hs.dialog_history(vis, hist)
        for x in ["mkdir -p out"] + [f"touch out/step-{i}.txt" for i in range(1, 25)]:
            self.assertIn(x, disp)
        self.assertNotIn("Waiting", disp)
        self.assertEqual(hs.dialog_choice(raw), "ok")
        noise = "  Would you like to 看看这个？\n" + "─" * 80 + "\n" + hist  # 聊天里像框顶的话不影响定位
        self.assertEqual(hs.dialog_history(vis, noise), (disp, raw))

    def test_prose_in_history_cannot_pose_as_box_top(self):
        # 半截框没写行数，历史又缺了开头：聊天里的 “Would you like to” 不能当框顶
        vis = "\n".join(l for l in cut_screen().splitlines() if "more lines" not in l)
        for prose in ("  Would you like to continue?", " Requesting permission for:"):
            self.assertEqual(hs.dialog_history(vis, prose + "\n" + vis), ("", ""))

    def test_claude_box_without_line_count_is_refused(self):
        vis_text = "\n".join(l for l in cut_screen().splitlines() if "more lines" not in l)
        self.assertEqual(hs.dialog_history(vis_text, full_history_no_marker()), ("", ""))  # 没有行数就核对不了
        # 旧框 + 缺了当前框开头的截断历史：不能拿旧框的顶拼给当前选项
        old = "\n".join([
            "─" * 80, " Bash command", " old command", "", "╌" * 80,
            " │ rm -rf /srv/old", "╌" * 80, "", " Do you want to proceed?",
            " ❯ 1. Yes", "   2. No", "", " Esc to cancel",
        ])
        self.assertEqual(hs.dialog_history(vis_text, old + "\n" + vis_text), ("", ""))

    def test_rejects_truncated_or_changed_history(self):
        vis = cut_screen()
        hist = full_history_for_cut()
        lines = hist.splitlines()
        # 历史被截断（少了框顶一行）：行数对不上 ↑ 14 more lines
        self.assertEqual(hs.dialog_history(vis, "\n".join(lines[1:])), ("", ""))
        # 少了一行命令：错位一行
        self.assertEqual(hs.dialog_history(vis, "\n".join(lines[:8] + lines[9:])), ("", ""))
        # 历史里混进旧的框（多一组 ╌ 分隔线 / 多条顶线）
        bad = hist.replace(" │ touch out/step-3.txt && \\", " │ touch out/step-3.txt && \\\n" + "╌" * 80)
        self.assertEqual(hs.dialog_history(vis, bad), ("", ""))
        # 两次抓屏之间可见屏幕变了（历史末尾对不上可见屏幕）
        self.assertEqual(hs.dialog_history(vis.replace("touch out/step-9.txt", "touch out/step-99.txt"), hist), ("", ""))
        # 只有可见屏幕（没有历史）或可见已经完整：不需要/不能拼
        self.assertEqual(hs.dialog_history(vis, vis), ("", ""))
        self.assertEqual(hs.dialog_history(sample("claude_long"), sample("claude_long")), ("", ""))

    def test_options_must_match_visible_screen(self):
        vis = cut_screen().replace(" ❯ 1. Yes", " ❯ 1. Yes\n   5. Something else")
        hist = full_history_for_cut().replace(" ↑ 14 more lines", "   5. Something else\n ↑ 14 more lines")
        # 行数也对不上，且选项不同：拒绝
        self.assertEqual(hs.dialog_history(vis, hist), ("", ""))


class AskFullPayloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="hubask-", dir=str(util.TMPBASE)))
        self.ui = util.load_module(HERE.parent / "ui.py", {"HUB_HOME": str(self.tmp), "HUB_UI_TOKEN": "ask"})
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.vis, self.hist = cut_screen(), full_history_for_cut()

    def fake_screen(self, vis, hist):
        self.ui.screen = lambda n, h=0, fresh=False: vis if not h else hist

    def test_full_from_history(self):
        self.fake_screen(self.vis, self.hist)
        r = self.ui.ask_full_payload("w")
        self.assertTrue(r["ok"])
        self.assertEqual(r["choice"], "ok")
        self.assertIn("mkdir -p out", r["text"])
        self.assertEqual(r["sig"], hs.dialog_id(hs.dialog_text(self.vis)))

    def test_history_unavailable_reports_reason(self):
        self.fake_screen(self.vis, self.vis)
        r = self.ui.ask_full_payload("w")
        self.assertFalse(r["ok"])
        self.assertIn("滚动历史里拿不到", r["reason"])
        self.assertEqual(r["text"], "")

    def test_visible_complete_needs_no_history(self):
        self.fake_screen(sample("claude_long"), "")
        r = self.ui.ask_full_payload("w")
        self.assertTrue(r["ok"])
        self.assertIn("mkdir -p out", r["text"])


class FullDialogApproveTest(unittest.TestCase):
    """看不到开头的确认框：点“看全”后允许。假终端会按上下键移动光标。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="hubask-", dir=str(util.TMPBASE)))
        self.ui = util.load_module(HERE.parent / "ui.py", {"HUB_HOME": str(self.tmp), "HUB_UI_TOKEN": "ask"})
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.keys = []
        self.chosen = None
        self.vis = cut_screen()
        self.hist = full_history_for_cut()
        self.vis_seq = None   # 可选：按调用次序返回的可见屏幕
        self.hist_seq = None  # 可选：按调用次序返回的历史
        self.ui.screen = self._screen
        self.ui.tmux = self._tmux
        self.ui.pane_pids = lambda: {"w": 1}  # 模拟会话进程还在跑（否则按已退出拒绝）
        self.ui.cli_running = lambda n, p=None: True

    def _split(self):
        return self.vis.splitlines(), self.hist.splitlines()

    def _screen(self, n, h=0, fresh=False):
        if h:
            if self.hist_seq:
                return self.hist_seq.pop(0) if len(self.hist_seq) > 1 else self.hist_seq[0]
            return self.hist
        if self.vis_seq:
            return self.vis_seq.pop(0) if len(self.vis_seq) > 1 else self.vis_seq[0]
        return self.vis

    def _options(self, lines):
        return [i for i, l in enumerate(lines) if hs.OPT.match(l)]

    def _move_cursor(self, k):
        if k not in ("Up", "Down"):
            return
        vlines, hlines = self._split()
        o = self._options(vlines)
        cur = next(n for n, i in enumerate(o) if vlines[i].lstrip().startswith(hs.CURSORS))
        new = cur + (1 if k == "Down" else -1)
        if not 0 <= new < len(o):
            return
        a, b = vlines[o[cur]], vlines[o[new]]
        import re as _re
        m = _re.search("[❯›>]", a)
        pos, ch = m.start(), m.group()
        vlines[o[cur]] = a[:pos] + " " + a[pos + 1:]
        vlines[o[new]] = b[:pos] + ch + b[pos + 1:]
        self.vis = "\n".join(vlines)
        self.hist = "\n".join(hlines[:-len(vlines)] + vlines)

    def _tmux(self, *a):
        k = a[-1]
        self.keys.append(k)
        if k == "Enter":
            vlines, _ = self._split()
            o = self._options(vlines)
            cur = next(i for i in o if vlines[i].lstrip().startswith(hs.CURSORS))
            self.chosen = vlines[cur]
        else:
            self._move_cursor(k)

    def seen(self):
        disp, _ = hs.dialog_history(cut_screen(), full_history_for_cut())
        return disp

    def test_full_seen_presses_only_once_yes(self):
        msg = self.ui._panel_approve("w", seen=self.seen())
        self.assertIn("已代为确认", msg)
        self.assertEqual(self.keys, ["Enter"])
        self.assertIn("1. Yes", self.chosen)
        self.assertNotIn("don't ask again", self.chosen)

    def test_wrong_cursor_moves_to_yet_never_wide_option(self):
        # 光标停在 4. No：只按 Up 移到 1. Yes，只选“只允许这一次”
        vlines = cut_screen().splitlines()
        idx = self._options(vlines)
        cur = next(i for i in idx if "1. Yes" in vlines[i])
        nxt = next(i for i in idx if "4. No" in vlines[i])
        pos = vlines[cur].index("❯")
        vlines[cur] = vlines[cur][:pos] + " " + vlines[cur][pos + 1:]
        vlines[nxt] = vlines[nxt][:pos] + "❯" + vlines[nxt][pos + 1:]
        self.vis = "\n".join(vlines)
        self.hist = "\n".join(self.hist.splitlines()[:-len(vlines)] + vlines)
        msg = self.ui._panel_approve("w", seen=self.seen())
        self.assertIn("已代为确认", msg)
        self.assertEqual(self.keys, ["Up", "Up", "Up", "Enter"])
        self.assertIn("1. Yes", self.chosen)

    def test_history_unavailable_refuses(self):
        self.hist = self.vis  # 滚动历史里也没有开头
        msg = self.ui._panel_approve("w", seen=self.seen())
        self.assertIn("滚动历史里也拿不到完整命令", msg)
        self.assertEqual(self.keys, [])

    def test_no_seen_refuses_full_path(self):
        msg = self.ui._panel_approve("w")
        self.assertIn("点一下看全", msg)
        self.assertEqual(self.keys, [])
        # 只发了屏幕上截断的那段（没点看全）也不行
        msg = self.ui._panel_approve("w", seen=cut_screen())
        self.assertIn("没有替你按", msg)
        self.assertEqual(self.keys, [])

    def test_top_command_changed_after_seen_is_refused(self):
        old = self.seen()
        changed = full_history_for_cut().replace("mkdir -p out", "rm -rf /srv/prod", 1)
        # 第一次抓屏（确认用户看到的是旧框）给旧历史，随后 press 重读得到换过的历史
        self.hist_seq = [self.hist, changed]
        msg = self.ui._panel_approve("w", seen=old)
        self.assertIn("确认框刚才变了", msg)
        self.assertEqual(self.keys, [])

    def test_dialog_swapped_to_short_after_seen_is_refused(self):
        old = self.seen()
        short = "Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        self.vis_seq = [self.vis, short]
        self.hist_seq = [self.hist, short]
        msg = self.ui._panel_approve("w", seen=old)
        self.assertIn("确认框刚才变了", msg)
        self.assertEqual(self.keys, [])

    def test_wide_option_after_full_seen_refused(self):
        bad_vis = cut_screen().replace(" ❯ 1. Yes", " ❯ 1. Yes, and don't ask again (p)")
        self.hist = full_history_for_cut().replace(" ❯ 1. Yes", " ❯ 1. Yes, and don't ask again (p)")
        self.vis = bad_vis
        seen = hs.dialog_history(bad_vis, self.hist)[0]
        self.assertTrue(seen)
        msg = self.ui._panel_approve("w", seen=seen)
        self.assertIn("没有“只允许这一次”的选项", msg)
        self.assertEqual(self.keys, [])


class PendingUnreadableTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.pane_pids = lambda: {"boss": 1}  # 模拟大总管进程在跑
        self.ui.cli_running = lambda n, p=None: True
        self.addCleanup(util.safe_rmtree, self.root)

    def test_unreadable_dialog_is_listed_without_allow(self):
        unread = "Pick one\n  ◆ Approve it\n  ◇ Reject it\n\n  Press enter to confirm or esc to cancel"
        self.ui.screen = lambda n, h=0, fresh=False: unread
        self.ui.sh = lambda *a, **k: (_ for _ in ()).throw(AssertionError("认不出选项不该调 ask-info"))
        items = self.ui.pending_items()
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["name"], it["ask_choice"], it["risk"], it["action"]), ("boss", "unreadable", "high", "ask_user"))
        self.assertIn("Pick one", it["ask_text"])
        self.assertTrue(it["ask_sig"])
        self.assertIn("认不出", it["reason"])
        self.assertFalse(self.ui._panel_approve("boss", seen=it["ask_text"]).startswith("已代为确认"))

    def test_partial_dialog_listed_for_look_full(self):
        cut = cut_screen()
        self.ui.screen = lambda n, h=0, fresh=False: cut if not h else full_history_for_cut()
        self.ui.sh = lambda *a, **k: json.dumps({"action": "ask_user", "reason": "命令太长，屏幕上看不到开头，请人工确认"})
        items = self.ui.pending_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["ask_choice"], "partial")
        self.assertEqual(items[0]["risk"], "medium")
        full = self.ui.ask_full_payload("boss")
        self.assertTrue(full["ok"])
        self.assertIn("mkdir -p out", full["text"])


if __name__ == "__main__":
    unittest.main()
