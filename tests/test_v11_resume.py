"""1.1-5 额度续跑：Claude 只选 /rate-limit-options 第2项；agy/codex 到点续。"""
import json
import contextlib
import io
import os
import stat
import time
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import util


def claude_limit_text(reset_ts):
    """真实 Claude 周额度提示格式（日期随时钟生成）。"""
    dt = datetime.fromtimestamp(reset_ts, ZoneInfo("America/Los_Angeles"))
    h = dt.hour % 12 or 12
    ampm = "am" if dt.hour < 12 else "pm"
    minute = f":{dt.minute:02d}" if dt.minute else ""
    return (f"⎿  You've hit your weekly limit · resets "
            f"{dt.strftime('%b')} {dt.day} at {h}{minute}{ampm} (America/Los_Angeles)")


def rate_limit_screen(cursor=1):
    """/rate-limit-options 四选项屏幕。"""
    opts = ["Stop and wait for limit to reset",
            "Wait here, then continue automatically shortly",
            "Switch to usage credits",
            "Upgrade your plan"]
    lines = ["  ⎿  You've hit your weekly limit · resets Dec 17 at 12pm (America/Los_Angeles)",
             "❯ /rate-limit-options", "─" * 60, "  What do you want to do?"]
    for i, text in enumerate(opts, 1):
        mark = "❯" if i == cursor else " "
        lines.append(f"  {mark} {i}. {text}")
    lines.append("  enter to confirm · esc to cancel")
    return "\n".join(lines)


class QuotaResumeTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp"),
                    "HUB_AGENT": "worker", "HUB_NOTIFY": "1", "HUB_QUOTA_RESUME": "1"})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "notify.log"
        util.fake_notify(self.bin)
        os.environ["HUB_NOTIFY_LOG"] = str(self.log)
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        (self.root / "backup").mkdir()
        (self.root / "tmp").mkdir()
        self.h.save(self.h.AGENTS, {"boss": "worker", "agents": {
            "worker": {"kind": "claude", "model": "x", "cwd": str(self.root),
                       "session_id": "11111111-2222-3333-4444-555555555555"}}})
        self.tasks = []
        self.h.save(self.h.TASKS, {"next": 10, "items": self.tasks})
        self.pids = {}
        self.running = False
        self.sid_busy = False
        self.up_calls = []
        self.up_works = True
        self.sent = []
        self.tmux_calls = []
        self.screen = ""
        self.down_moves = True
        self.h.pane_pids = lambda: dict(self.pids)
        self.h.cli_running = lambda name, pids=None: self.running
        self.h._sid_in_use = lambda sid: self.sid_busy
        self.cmd_up_real = self.h.cmd_up
        self.h.cmd_up = self._up
        self.h.deliver = self._deliver
        self.h._capture = lambda name, history=0: self.screen
        self.h.tmux = self._tmux

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_quota_examples_still_match_but_quoted_prose_does_not(self):
        quota = self.h.hubquota.quota
        self.assertTrue(quota("agy", "⚠ Individual quota reached. Resets in 4h."))
        self.assertTrue(quota("claude", claude_limit_text(time.time() + 3600)))
        self.assertFalse(quota("agy", "说明：屏幕上引用了 Individual quota reached 作为例子"))
        self.assertFalse(quota("claude", "引用内容：You've hit your weekly limit · resets later"))
        self.assertFalse(quota("claude", "> ⎿  You've hit your weekly limit · resets later"))

    def _tmux(self, *args, **kwargs):
        self.tmux_calls.append(args)
        if args and args[-1] == "Down" and self.down_moves:
            self.screen = rate_limit_screen(2)

    def _up(self, args):
        self.up_calls.append(list(args))
        if self.up_works:
            self.pids = {"worker": 123}
            self.running = True

    def _deliver(self, to, msg, sender=None, extra=None):
        self.sent.append((to, msg, sender, extra))
        return {"id": "x"}

    def _kind(self, kind):
        r = self.h.reg(); r["agents"]["worker"]["kind"] = kind
        self.h.save(self.h.AGENTS, r)

    def _quota(self, kind="agy", reset_ts=None, now=None):
        now = time.time() if now is None else now
        if reset_ts is None:
            # 固定到“当前分钟之后第 11 分钟”，避免整点边界造成倒计时文本抖动
            reset_ts = (int(now) // 60 + 11) * 60
        text = (claude_limit_text(reset_ts) if kind == "claude"
                else "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. "
                     f"Resets in 0h{(reset_ts - now) // 60:.0f}m{(reset_ts - now) % 60:.0f}s.")
        info = self.h.hubquota.quota_status(kind, text, self.h.HOME / "state", "worker", now=now)
        self.assertAlmostEqual(float(info["reset_at"]), float(reset_ts), delta=2)
        return info["reset_at"]

    def _task(self, status="进行中", tid=1):
        self.tasks.append({"id": tid, "title": "继续写报告", "owner": "worker",
                           "status": status, "notes": [],
                           "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        self.h.save(self.h.TASKS, {"next": tid + 1, "items": self.tasks})

    def _menu(self, cursor=1, option2="Wait here, then continue automatically shortly"):
        text = rate_limit_screen(cursor)
        if option2 != "Wait here, then continue automatically shortly":
            text = text.replace("Wait here, then continue automatically shortly", option2)
        self.screen = text

    # ---------- Claude/ollama：只选 /rate-limit-options 第 2 项 ----------
    def test_real_rate_limit_menu_parses_only_option_two(self):
        m = self.h.hubquota.rate_limit_menu(rate_limit_screen(1))
        self.assertTrue(m["valid"])
        self.assertEqual(m["cursor"], 1)
        self.assertIn("Wait here", m["option2"])
        bad = self.h.hubquota.rate_limit_menu(rate_limit_screen(1).replace(
            "Wait here, then continue automatically shortly", "Upgrade your plan"))
        self.assertFalse(bad["valid"])

    def test_menu_sample_selects_option_two(self):
        menu_text = rate_limit_screen(1)
        self.assertIn("Upgrade your plan", menu_text)
        self.assertIn("Switch to usage credits", menu_text)
        m = self.h.hubquota.rate_limit_menu(menu_text)
        self.assertTrue(m and m["valid"], m)
        self.assertEqual(m["cursor"], 1)
        self.assertIn("Wait here", m["option2"])
        # 用这份文本跑一遍：只允许 Down + Enter
        self._quota("claude")
        self.screen = menu_text
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu")])
        self.assertEqual([c[-1] for c in self.tmux_calls], ["Down", "Enter"])
        # 403 网络报错样例不能被当额度菜单
        self.assertIsNone(self.h.hubquota.rate_limit_menu(
            "∷ API Error: Request blocked before it reached Anthropic's API (HTTP 403)"))

    def test_menu_copied_into_conversation_middle_is_not_active(self):
        menu = rate_limit_screen(1)
        text = "普通对话第一行\n" + menu + "\n❯ \n"
        self.assertIsNone(self.h.hubquota.rate_limit_menu(text))
        self._quota("claude")
        self.screen = text
        self.assertEqual(self.h.resume_tick(), [])
        self.assertEqual(self.tmux_calls, [])

    def test_menu_without_bottom_footer_is_not_active(self):
        text = rate_limit_screen(1).replace("enter to confirm · esc to cancel", "")
        self.assertIsNone(self.h.hubquota.rate_limit_menu(text))

    def test_bottom_menu_while_hook_busy_does_not_press(self):
        self._quota("claude")
        self._menu(1)
        (self.h.HOME / "state" / "worker.json").write_text(
            json.dumps({"state": "busy", "since": time.time()}))
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_blocked")])
        self.assertEqual(self.tmux_calls, [])

    def test_duplicate_option_two_is_ambiguous_and_not_used(self):
        text = rate_limit_screen(1).replace(
            "  enter to confirm · esc to cancel",
            "    2. Wait here, then continue automatically shortly\n"
            "  enter to confirm · esc to cancel")
        m = self.h.hubquota.rate_limit_menu(text)
        self.assertFalse(m["valid"])

    def test_no_menu_does_nothing(self):
        self._quota("claude")
        self.screen = "❯ 普通空闲画面"
        self.assertEqual(self.h.resume_tick(), [])
        self.assertEqual(self.tmux_calls, [])

    def test_menu_selects_option_two_with_down_enter_only(self):
        self._quota("claude")
        self._task()
        self._menu(1)
        acts = self.h.resume_tick()
        self.assertEqual(acts, [("worker", None, "menu")])
        self.assertEqual(len(self.tmux_calls), 2)
        self.assertEqual(self.tmux_calls[0][-1], "Down")
        self.assertEqual(self.tmux_calls[1][-1], "Enter")
        flat = " ".join(str(x) for c in self.tmux_calls for x in c)
        self.assertNotIn("3", flat.replace("hub-", ""))  # 不按 3/4/数字键
        self.assertNotIn("4", flat)
        self.assertEqual(self.h.hubquota.quota_info(
            self.h.HOME / "state", "worker")["menu_choice"], "wait")
        self.assertTrue(self.h.hubquota.quota_info(
            self.h.HOME / "state", "worker")["resume_task_bound_at"])
        self.assertIn("Wait here", self.log.read_text())
        # 同一周期只选一次
        self.assertEqual(self.h.resume_tick(), [])
        self.assertEqual(len(self.tmux_calls), 2)

    def test_menu_can_be_selected_again_in_next_quota_cycle(self):
        reset = self._quota("claude")
        self._menu(1)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu")])
        self.assertEqual(len(self.tmux_calls), 2)
        # 新的额度报错（新重置时间）才允许再选一次
        self._quota("claude", reset_ts=reset + 3600)
        self._menu(1)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu")])
        self.assertEqual(len(self.tmux_calls), 4)

    def test_menu_aborts_without_enter_if_cursor_check_fails(self):
        self._quota("claude")
        self._menu(1)
        self.down_moves = False  # 模拟屏幕没跟上/被改动
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_abort")])
        self.assertEqual([c[-1] for c in self.tmux_calls], ["Down"])
        self.assertIn("未按回车", self.log.read_text())
        self.assertTrue(self.h.hubquota.quota_info(
            self.h.HOME / "state", "worker")["menu_aborted_at"])

    def test_menu_cursor_already_on_two_just_enter(self):
        self._quota("claude")
        self._menu(2)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu")])
        self.assertEqual(len(self.tmux_calls), 1)
        self.assertEqual(self.tmux_calls[0][-1], "Enter")

    def test_menu_text_mismatch_presses_nothing_and_notifies_once(self):
        self._quota("claude")
        self._menu(1, option2="Do something else")
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_warn")])
        self.assertEqual(self.tmux_calls, [])
        self.assertIn("选项文案不符", self.log.read_text())
        n = self.log.read_text().count("display notification")
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_warn")])
        self.assertEqual(self.log.read_text().count("display notification"), n)

    def test_menu_cursor_on_third_option_presses_nothing(self):
        self._quota("claude")
        self._menu(3)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_warn")])
        self.assertEqual(self.tmux_calls, [])

    def test_stopped_session_menu_is_not_selected(self):
        self._quota("claude")
        self._menu(1)
        r = self.h.reg(); r["agents"]["worker"]["stopped"] = True
        self.h.save(self.h.AGENTS, r)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "stopped")])
        self.assertEqual(self.tmux_calls, [])
        self.assertTrue(self.h.hubquota.quota_info(
            self.h.HOME / "state", "worker")["menu_aborted_at"])
        self.assertIsNone(self.h.hubquota.quota_info(
            self.h.HOME / "state", "worker")["menu_choice"])

    def test_menu_selected_wait_blocks_timer_resume(self):
        reset = self._quota("claude")
        self._menu(1)
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu")])
        self.screen = "❯ 普通空闲画面"  # 菜单已被选走/关闭
        self._task()
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [])
        self.assertEqual(self.sent, [])

    def test_claude_menu_closed_falls_back_to_timer(self):
        reset = self._quota("claude")
        self._task()
        self.running = True
        self.pids = {"worker": 123}
        self.screen = "❯ 普通空闲画面"  # 菜单被 Esc 关掉/根本没出现
        self.assertEqual(self.h.resume_tick(now=reset - 5), [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("额度已恢复，请继续任务 #1", self.sent[0][1])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 10), [])

    def test_menu_aborted_then_closed_falls_back_once(self):
        reset = self._quota("claude")
        self._menu(1)
        self.down_moves = False
        self.assertEqual(self.h.resume_tick(), [("worker", None, "menu_abort")])
        self.screen = "❯ 普通空闲画面"
        self._task()
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 2), [])

    # ---------- agy/codex：自己的到点续跑 ----------
    def test_agy_real_screen_waits_until_reset_then_resumes_once(self):
        self._kind("agy")
        now = time.time()
        reset = self._quota("agy", now=now)
        self._task("进行中")
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset - 5), [])
        self.assertEqual(self.sent, [])
        acts = self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1)
        self.assertEqual(acts, [("worker", 1, "sent")])
        self.assertEqual(self.up_calls, [])
        self.assertEqual(len(self.sent), 1)
        to, msg, sender, extra = self.sent[0]
        self.assertEqual(to, "worker")
        self.assertIn("额度已恢复，请继续任务 #1", msg)
        self.assertTrue(extra and extra.get("quota_resume"))
        self.assertIn("已自动继续任务 #1", self.log.read_text())
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 10), [])
        self.assertEqual(len(self.sent), 1)
        # 下一个额度周期可以再续一次
        reset2 = self._quota("agy", reset_ts=reset + 3600, now=reset + 20)
        self.assertEqual(self.h.resume_tick(now=reset2 - 1), [])
        self.assertEqual(self.h.resume_tick(now=reset2 + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 2)

    def test_stopped_session_is_never_resumed(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        r = self.h.reg(); r["agents"]["worker"]["stopped"] = True
        self.h.save(self.h.AGENTS, r)
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "stopped")])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.up_calls, [])
        r = self.h.reg(); r["agents"]["worker"].pop("stopped"); self.h.save(self.h.AGENTS, r)
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 2), [])

    def test_no_task_sends_nothing(self):
        self._kind("agy")
        reset = self._quota("agy")
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "no_task")])
        self.assertEqual(self.sent, [])

    def test_exited_session_is_never_started_after_reset(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "exited")])
        self.assertEqual(self.up_calls, [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 2), [])
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 3), [])
        qi = self.h.hubquota.quota_info(self.h.HOME / "state", "worker")
        self.assertIsNone(qi.get("resume_skipped"))
        self.assertEqual(self.sent, [])

    def test_completed_quota_cycle_task_is_not_replaced_by_another_task(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task(tid=84)
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.tasks[0]["status"] = "完成"
        self._task(tid=88)
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "old_task")])
        self.assertEqual(self.sent, [])

    def test_task_older_than_24_hours_is_not_bound_or_resumed(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.tasks[0]["created"] = datetime.fromtimestamp(reset - 25 * 3600).strftime("%Y-%m-%d %H:%M:%S")
        self.h.save(self.h.TASKS, {"next": 2, "items": self.tasks})
        self.running = True
        self.pids = {"worker": 123}
        self.assertIsNone(self.h._resume_task("worker", now=reset - 1))
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "no_task")])
        self.assertEqual(self.sent, [])

    def test_started_ts_counts_as_recent_task_activity(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.tasks[0]["created"] = datetime.fromtimestamp(reset - 26 * 3600).strftime("%Y-%m-%d %H:%M:%S")
        self.tasks[0]["started_ts"] = datetime.fromtimestamp(reset - 3600).strftime("%Y-%m-%d %H:%M:%S")
        self.h.save(self.h.TASKS, {"next": 2, "items": self.tasks})
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.assertEqual(self.h.hubquota.quota_info(self.h.HOME / "state", "worker")["resume_task_id"], 1)
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])

    def test_due_unbound_quota_falls_back_to_current_task_search(self):
        self._kind("agy")
        now = time.time()
        reset = now - 10
        self._quota("agy", reset_ts=reset, now=now - 60)
        self._task()
        self.tasks[0]["created"] = datetime.fromtimestamp(reset - 120).strftime("%Y-%m-%d %H:%M:%S")
        self.tasks[0]["started_ts"] = datetime.fromtimestamp(reset - 60).strftime("%Y-%m-%d %H:%M:%S")
        self.h.save(self.h.TASKS, {"next": 2, "items": self.tasks})
        self.running = True
        self.pids = {"worker": 123}
        self.assertEqual(self.h.hubquota.quota_info(self.h.HOME / "state", "worker").get("resume_task_bound_at"), None)
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])

    def test_exited_session_is_not_started_before_reset(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.assertEqual(self.up_calls, [])
        self.assertEqual(self.sent, [])

    def test_hub_up_blocks_before_reset(self):
        self._kind("agy")
        self._quota("agy")
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda name, pids=None: False
        self.h._sid_in_use = lambda sid: False
        launched = []
        self.h.launch = lambda name, agent: launched.append(name)
        self.h.cmd_up = self.cmd_up_real
        self.h.cmd_up(["worker", "--auto"])
        self.assertEqual(launched, [])

    def test_automatic_model_restart_blocks_before_quota_reset(self):
        self._kind("agy")
        self._quota("agy")
        launched = []
        self.h.launch = lambda name, agent: launched.append(name)
        self.h._restart_with("worker", self.h.reg()["agents"]["worker"], automatic=True)
        self.assertEqual(launched, [])
        self.assertEqual(self.tmux_calls, [])

    def test_auto_start_is_limited_to_once_per_hour_and_failed_attempt_notifies(self):
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda name, pids=None: False
        self.h._sid_in_use = lambda sid: False
        self.h.cmd_up = self.cmd_up_real
        notices = []
        self.h.notify_now = lambda eid, project, text: notices.append(text)
        launch_calls = []
        self.h.launch = lambda name, agent: (launch_calls.append(name),
            (_ for _ in ()).throw(SystemExit("fake launch failure")))[1]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.h.cmd_up(["worker", "--auto"])
        self.assertTrue(self.h.hubquota.auto_start_last(self.h.HOME / "state", "worker").get("failed"),
                        (launch_calls, self.h.hubquota.auto_start_last(self.h.HOME / "state", "worker"), output.getvalue()))
        self.h.cmd_up(["worker", "--auto"])
        self.assertEqual(launch_calls, ["worker"])
        self.assertEqual(len(notices), 1)

    def test_successful_auto_start_then_exit_is_not_reported_as_failed(self):
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda name, pids=None: False
        self.h._sid_in_use = lambda sid: False
        self.h.cmd_up = self.cmd_up_real
        base = 1_900_000_000.0
        self.h.hubquota.mark_auto_start(self.h.HOME / "state", "worker", base)
        self.h.hubquota.mark_auto_start_running(self.h.HOME / "state", "worker")
        notices = []
        self.h.notify_now = lambda eid, project, text: notices.append(text)
        old_time = self.h.time.time
        self.h.time.time = lambda: base + 150
        try:
            self.h.cmd_up(["worker", "--auto"])
        finally:
            self.h.time.time = old_time
        rec = self.h.hubquota.auto_start_last(self.h.HOME / "state", "worker")
        self.assertTrue(rec.get("running_seen"))
        self.assertFalse(rec.get("failed"))
        self.assertEqual(notices, [])

    def test_exited_session_is_skipped_even_when_session_id_is_in_use(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.sid_busy = True
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "exited")])
        self.assertEqual(self.up_calls, [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 2), [])

    def test_exited_session_is_skipped_without_attempting_start(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.up_works = False
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", None, "exited")])
        self.assertEqual(self.up_calls, [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 2), [])

    def test_resume_notification_respects_project_mute(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.running = True
        self.pids = {"worker": 123}
        cfg = self.h.hubconfig.load(); cfg["notify_muted_projects"] = ["hq"]
        self.h.hubconfig.save(cfg)
        self.assertEqual(self.h.resume_tick(now=reset - 1), [])
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.log.exists() and self.log.read_text().strip())

    def test_total_switch_off(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.running = True
        cfg = self.h.hubconfig.load(); cfg["quota_auto_resume"] = False
        self.h.hubconfig.save(cfg)
        self.assertEqual(self.h.resume_tick(now=reset + self.h.hubquota.RESUME_GRACE_SEC + 1), [])
        self.assertEqual(self.sent, [])

    def test_per_session_clock_switch_persists_and_suppresses_resume(self):
        self._kind("agy")
        reset = self._quota("agy")
        self._task()
        self.running = True
        self.pids = {"worker": 123}
        self.assertTrue(self.h.hubquota.set_auto_resume(self.h.HOME / "state", "worker", False))
        self.assertIs(self.h.hubquota.quota_info(self.h.HOME / "state", "worker")["auto_resume"], False)
        self._quota("agy", reset_ts=reset + 3600, now=reset + self.h.hubquota.RESUME_GRACE_SEC + 10)
        self.assertIs(self.h.hubquota.quota_info(self.h.HOME / "state", "worker")["auto_resume"], False)
        self.assertEqual(self.h.resume_tick(now=reset + 3601), [])
        self.assertEqual(self.sent, [])

    def test_login_screen_is_labeled_and_notified_once(self):
        self._kind("agy")
        self.running = True
        self.pids = {"worker": 123}
        self.screen = "Eligibility token expired. Sign in to continue."
        notices = []
        self.h.notify_now = lambda eid, project, text: notices.append(text)
        # 合成登录页样例：用于回归分类/阻断，不代表实际截图。
        self.assertEqual(self.h.detect_status("worker", self.h.reg()["agents"]["worker"], self.pids)[0], "needs_login")
        self.assertEqual(self.h.detect_status("worker", self.h.reg()["agents"]["worker"], self.pids)[0], "needs_login")
        self.assertEqual(notices, [])
        self.assertFalse((self.h.HOME / "state" / "needs-login.json").exists())
        self.assertEqual(self.h.detect_status("worker", self.h.reg()["agents"]["worker"], self.pids,
                                              notify_login=True)[0], "needs_login")
        self.assertEqual(self.h.detect_status("worker", self.h.reg()["agents"]["worker"], self.pids,
                                              notify_login=True)[0], "needs_login")
        self.assertEqual(len(notices), 1)

    def test_login_prompts_are_recognized_for_cli_families(self):
        for kind, screen in (("agy", "Eligibility token expired. Sign in to continue."),
                             ("agy", "Google Cloud Code Assist\nSign in with Google"),
                             ("agy", "Antigravity CLI\nSign in with Google to continue"),
                             ("agy", "https://accounts.google.com/o/oauth2/auth?client_id=example"),
                             ("claude", "Select login method:\n❯ 1. Claude account\n  2. Anthropic Console"),
                             ("claude", "Invalid API key · Please run /login\n────\n❯ \n────"),
                             ("codex", "> 1. Sign in with ChatGPT"),
                             ("codex", "Press Enter to continue / log in"),
                             ("claude", "Please run /login"),
                             ("claude", "Invalid API key · Please run /login")):
            self.assertTrue(self.h.hubstate.needs_login(screen, kind), kind)

    def test_login_detection_excludes_framed_prompt_and_agnostic_prose(self):
        prompt = "Claude output: please run /login later\n────\n❯ /help\n────"
        self.assertTrue(self.h.hubstate.has_session_input(prompt))
        self.assertFalse(self.h.hubstate.needs_login(prompt, "claude"))
        self.assertFalse(self.h.hubstate.needs_login(
            "I will open the browser and check how the auth flow behaves", "agy"))
        self.assertFalse(self.h.hubstate.needs_login("grep result: eligibility token has expired", "agy"))
        self.assertFalse(self.h.hubstate.needs_login(
            "The guide says Sign in with Google to continue", "agy"))
        self.assertFalse(self.h.hubstate.needs_login(
            "grep output: Sign in with Google to continue", "agy"))

    def test_normal_prompt_busy_and_quoted_login_prose_are_not_login_screens(self):
        cases = (
            ("agy", "Agent output: 请登录后继续讨论\n> "),
            ("codex", "• Working (3s • esc to interrupt)\nSign in with ChatGPT"),
            ("claude", "引用文本：Please run /login\n❯ "),
            ("claude", "⎿ Please run /login\nStill processing"),
        )
        for kind, screen in cases:
            self.assertFalse(self.h.hubstate.needs_login(screen, kind), (kind, screen))

    def test_detect_status_reuses_single_screen_capture(self):
        self._kind("agy")
        self.running = True
        self.pids = {"worker": 123}
        captures = []
        self.h._capture = lambda name, history=0: captures.append(history) or "Agent says log in later\n> "
        result = self.h.detect_status("worker", self.h.reg()["agents"]["worker"], self.pids)
        self.assertEqual(result[0], "idle")
        self.assertEqual(captures, [0])

    def test_detect_skips_login_screen_when_cli_stopped_and_skips_fresh_hook_capture(self):
        captures = []
        login = "Select login method:\n❯ 1. Claude account"
        off = self.h.hubstate.detect("worker", "claude", True, False,
                                     lambda h: captures.append(h) or login, lambda *x: False,
                                     self.h.HOME / "state")
        self.assertEqual(off[0], "off")
        self.assertEqual(captures, [])
        state_dir = self.h.HOME / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "worker.json").write_text(json.dumps({"state": "idle", "since": time.time()}))
        idle = self.h.hubstate.detect("worker", "claude", True, True,
                                      lambda h: captures.append(h) or login, lambda *x: False, state_dir)
        self.assertEqual(idle[0], "idle")
        self.assertEqual(captures, [])

    def test_stale_login_screen_does_not_block_auto_start(self):
        self._kind("agy")
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {"worker": 123}
        self.h.cli_running = lambda name, pids=None: False
        self.h._capture = lambda name, history=0: "Google Cloud Code Assist\nSign in with Google"
        self.h.cmd_up = self.cmd_up_real
        launches, notices = [], []
        self.h.launch = lambda name, agent: launches.append(name)
        self.h.notify_now = lambda eid, project, text: notices.append(text)
        self.h.cmd_up(["worker", "--auto"])
        self.assertEqual(launches, ["worker"])
        self.assertEqual(notices, [])

    def test_force_start_allows_login_screen_for_manual_recovery(self):
        self._kind("claude")
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {"worker": 123}
        self.h.cli_running = lambda name, pids=None: False
        self.h._capture = lambda name, history=0: "Select login method:\n❯ 1. Claude account"
        self.h.cmd_up = self.cmd_up_real
        launches = []
        self.h.launch = lambda name, agent: launches.append(name)
        agent_id = os.environ.pop("HUB_AGENT", None)  # 用户终端/面板手动恢复
        try:
            self.h.cmd_up(["worker", "--force"])
        finally:
            if agent_id is not None:
                os.environ["HUB_AGENT"] = agent_id
        self.assertEqual(launches, ["worker"])

    def test_login_screen_blocks_queued_delivery_without_up(self):
        self._kind("codex")
        self.running = True
        self.pids = {"worker": 123}
        self.screen = "Sign in with ChatGPT"
        self.h.inbox_append("worker", "caller", "继续执行")
        self.h.deliver_pass()
        self.assertEqual(self.up_calls, [])
        self.assertEqual(self.tmux_calls, [])
        self.assertEqual(self.h.inbox_read("worker")[0]["status"], "queued")

    def test_manual_force_start_does_not_consume_auto_start_limit(self):
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda name, pids=None: False
        self.h._sid_in_use = lambda sid: False
        self.h.cmd_up = self.cmd_up_real
        launches = []
        self.h.launch = lambda name, agent: launches.append(name)
        agent_id = os.environ.pop("HUB_AGENT", None)  # 用户终端/面板手动恢复
        try:
            self.h.cmd_up(["worker", "--force"])
        finally:
            if agent_id is not None:
                os.environ["HUB_AGENT"] = agent_id
        self.assertEqual(launches, ["worker"])
        self.assertEqual(self.h.hubquota.auto_start_last(self.h.HOME / "state", "worker"), {})

    def test_manual_all_restore_does_not_consume_auto_start_limit(self):
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.launch = lambda name, agent: None
        self.h.cmd_up = self.cmd_up_real
        self.h.cmd_up(["--manual"])
        self.assertEqual(self.h.hubquota.auto_start_last(self.h.HOME / "state", "worker"), {})


if __name__ == "__main__":
    unittest.main()
