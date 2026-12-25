import contextlib
import io
import json
import os
import shutil
import time
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class WatchdogTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        env = dict(env, HUB_WATCHDOG="1")
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        cfg = self.h.hubconfig.load()
        cfg["watchdog_recover_boss"] = True  # 本类专门测自动恢复；隔离根默认已关闭
        self.h.hubconfig.save(cfg)
        self._saved_allow = os.environ.get("HUB_ALLOW_AUTOUP")
        os.environ["HUB_ALLOW_AUTOUP"] = "1"
        run(self.h, "add", "boss", "claude", "--model", "opus", "--boss")
        run(self.h, "add", "worker", "claude", "--model", "sonnet")
        self.h.inbox = {}
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None
        self.h.deliver = lambda to, msg, sender=None: self.h.inbox_append(
            to, sender or self.h.current_sender(), msg)
        self.h.cmd_up = lambda args: None
        self.h.pane_pids = lambda: {"boss": 1, "worker": 2}
        self.h.cli_running = lambda n, p=None: True
        self.roles = {"boss": "idle", "worker": "idle"}
        self.h.detect_status = lambda n, a, p=None: (self.roles.get(n, "idle"), "", "")

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        if self._saved_allow is None:
            os.environ.pop("HUB_ALLOW_AUTOUP", None)
        else:
            os.environ["HUB_ALLOW_AUTOUP"] = self._saved_allow
        util.safe_rmtree(self.tmp)

    def inbox(self, name):
        return self.h.inbox_read(name)

    def test_pending_acceptance_reminds_once_then_after_interval(self):
        self.h.save(self.h.TASKS, {"items": [
            {"id": 1, "title": "T", "owner": "worker", "status": "完成", "notes": []}]})
        now = time.time()
        self.h.watchdog_tick(now=now)
        es = self.inbox("boss")
        self.assertTrue(any("待验收" in e["text"] and "#1" in e["text"] for e in es))
        n1 = len(es)
        self.h.watchdog_tick(now=now + 30)          # 间隔内不重复
        self.assertEqual(len(self.inbox("boss")), n1)
        self.h.watchdog_tick(now=now + 11 * 60)     # 超过默认 10 分钟再提醒
        self.assertGreater(len(self.inbox("boss")), n1)

    def test_acceptance_note_stops_reminder(self):
        self.h.save(self.h.TASKS, {"items": [
            {"id": 1, "title": "T", "owner": "worker", "status": "完成",
             "notes": ["2026-12-14 10:00:00 boss: boss 验收通过"]}]})
        self.h.watchdog_tick(now=time.time())
        self.assertFalse(any("待验收" in e["text"] for e in self.inbox("boss")))

    def _accept_reminder(self, items, now=None):
        self.h.save(self.h.TASKS, {"items": items})
        self.h.watchdog_tick(now=now or time.time())
        return "\n".join(e["text"] for e in self.inbox("boss") if "待验收" in e["text"])

    @staticmethod
    def _stamp(ts):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))

    def test_boss_change_ignores_old_tasks_but_reports_new(self):
        run(self.h, "boss", "worker")
        run(self.h, "boss", "boss")          # 换人后上任时间刷新
        since = self.h.reg()["boss_since"]
        run(self.h, "boss", "boss")          # 重复指定同一个人不刷新
        self.assertEqual(self.h.reg()["boss_since"], since)
        text = self._accept_reminder([
            {"id": 11, "title": "旧", "owner": "worker", "status": "完成", "notes": [],
             "done_ts": self._stamp(since - 60)},
            {"id": 12, "title": "旧，只有备注时间", "owner": "worker", "status": "完成",
             "notes": [self._stamp(since - 60) + " worker: 做完了"]},
            {"id": 13, "title": "新", "owner": "worker", "status": "完成", "notes": [],
             "done_ts": self._stamp(since)},
            {"id": 14, "title": "新，已验收", "owner": "worker", "status": "完成",
             "notes": [self._stamp(since) + " boss: 验收通过"], "done_ts": self._stamp(since)}])
        self.assertIn("#13", text)
        for old in ("#11", "#12", "#14"):
            self.assertNotIn(old, text)

    def test_rework_note_stops_reminder_until_done_again(self):
        now = time.time()
        note = self._stamp(now + 60) + " boss: 1111 返工：双击会按两次"
        text = self._accept_reminder([
            {"id": 31, "title": "已退回", "owner": "worker", "status": "完成",
             "notes": [note], "done_ts": self._stamp(now + 30)},
            {"id": 32, "title": "退回后又做完", "owner": "worker", "status": "完成",
             "notes": [note], "done_ts": self._stamp(now + 90)},
            {"id": 33, "title": "执行者自己写", "owner": "worker", "status": "完成",
             "notes": [self._stamp(now + 95) + " worker: 返工：改好了"], "done_ts": self._stamp(now + 90)}], now + 120)
        self.assertNotIn("#31", text)
        self.assertIn("#32", text)
        self.assertIn("#33", text)

    def test_acceptance_by_former_boss_counts_but_not_by_owner(self):
        now = time.time()
        text = self._accept_reminder([
            {"id": 21, "title": "前任验收", "owner": "worker", "status": "完成",
             "notes": [self._stamp(now) + " pm: pm 验收通过"], "done_ts": self._stamp(now)},
            {"id": 22, "title": "执行者自己写", "owner": "worker", "status": "完成",
             "notes": [self._stamp(now) + " worker: 验收通过，全过"], "done_ts": self._stamp(now)}], now)
        self.assertNotIn("#21", text)
        self.assertIn("#22", text)

    def test_no_boss_record_falls_back_to_three_days(self):
        r = self.h.reg(); r.pop("boss_since", None); self.h.save(self.h.AGENTS, r)
        now = time.time()
        text = self._accept_reminder([
            {"id": 31, "title": "4 天前", "owner": "worker", "status": "完成", "notes": [],
             "done_ts": self._stamp(now - 4 * 86400)},
            {"id": 32, "title": "昨天", "owner": "worker", "status": "完成", "notes": [],
             "done_ts": self._stamp(now - 86400)}], now)
        self.assertNotIn("#31", text)
        self.assertIn("#32", text)

    def test_ask_reminds_once_per_stuck_episode(self):
        self.roles["worker"] = "ask"
        self.h._capture = lambda n, h=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No\nenter to confirm"
        now = time.time()
        self.h.watchdog_tick(now=now)
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 1)
        self.h.watchdog_tick(now=now + 5)           # 还卡着：不重复
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 1)
        self.roles["worker"] = "idle"
        self.h.watchdog_tick(now=now + 10)
        self.roles["worker"] = "ask"
        self.h.watchdog_tick(now=now + 20)          # 新一次卡住：再提醒
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 2)

    def test_ask_state_without_screen_options_does_not_remind(self):
        self.roles["worker"] = "ask"
        self.h._capture = lambda n, h=0: "普通输出，没有确认框\n❯ "
        self.h.watchdog_tick(now=time.time())
        self.assertFalse(any("卡在确认框" in e["text"] for e in self.inbox("boss")))
        self.h._capture = lambda n, h=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No"
        self.h.watchdog_tick(now=time.time() + 5)
        self.assertTrue(any("卡在确认框" in e["text"] for e in self.inbox("boss")))

    def test_ask_same_dialog_fingerprint_dedupes_flash_and_changed_dialog_renotifies(self):
        self.roles["worker"] = "ask"
        dlg_a = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nenter to confirm"
        dlg_b = "Do you trust the files in this folder?\n❯ 1. No, exit\n  2. Yes, I trust this folder"
        self.h._capture = lambda n, h=0: dlg_a
        now = time.time()
        self.h.watchdog_tick(now=now)
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 1)
        # 屏幕重绘闪断（state 仍 ask，但这一轮抓不到确认框）：不应重复通知
        self.h._capture = lambda n, h=0: "redraw frame only\n"
        self.h.watchdog_tick(now=now + 5)
        self.h._capture = lambda n, h=0: dlg_a
        self.h.watchdog_tick(now=now + 10)
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 1)
        # 同一个会话换成另一个确认框：按新指纹再提醒一次
        self.h._capture = lambda n, h=0: dlg_b
        self.h.watchdog_tick(now=now + 15)
        self.assertEqual(sum("卡在确认框" in e["text"] for e in self.inbox("boss")), 2)

    def test_ask_quoted_sample_does_not_remind(self):
        self.roles["worker"] = "ask"
        self.h._capture = lambda n, h=0: (
            "```text\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n```")
        self.h.watchdog_tick(now=time.time())
        self.assertFalse(any("卡在确认框" in e["text"] for e in self.inbox("boss")))

    def test_ask_info_no_screen_returns_none(self):
        self.h._capture = lambda n, h=0: "普通输出\n❯ "
        out = run(self.h, "ask-info", "worker")
        self.assertIn('"action": "none"', out)

    def test_idle_worker_and_blocked_and_stale(self):
        self.h.save(self.h.TASKS, {"items": [
            {"id": 1, "title": "B", "owner": "worker", "status": "受阻", "notes": []},
            {"id": 2, "title": "S", "owner": "worker", "status": "进行中",
             "created": "2026-12-14 00:00:00", "notes": []}]})
        self.h.watchdog_tick(now=time.time())
        text = "\n".join(e["text"] for e in self.inbox("boss"))
        self.assertIn("受阻", text)
        self.assertIn("进行中超过", text)
        self.assertNotIn("空闲无活", text)  # worker 有进行中任务，不算空闲
        # M4-2：提醒负责人汇报进度（抄送 boss）
        self.assertTrue(any("汇报进度" in e["text"] for e in self.inbox("worker")))

    def test_watchdog_messages_do_not_count_unread(self):
        e = self.h.inbox_append("boss", "看门狗", "提醒")
        es = self.h.inbox_read("boss")
        es[-1].update(status="delivered", ts="2026-12-14 00:00:00", read=False)
        self.h.inbox_write("boss", es)
        self.h.watchdog_tick(now=time.time())
        text = "\n".join(x["text"] for x in self.inbox("boss"))
        self.assertNotIn("未读通知", text)

    def test_all_done_and_accepted_no_idle_reminder(self):
        self.h.save(self.h.TASKS, {"items": [
            {"id": 1, "title": "T", "owner": "worker", "status": "完成",
             "notes": ["2026-12-14 boss: 验收通过"]}]})
        self.h.watchdog_tick(now=time.time())
        text = "\n".join(e["text"] for e in self.inbox("boss"))
        self.assertNotIn("空闲无活", text)

    def test_empty_task_board_no_idle_reminder(self):
        self.h.save(self.h.TASKS, {"items": []})
        self.h.watchdog_tick(now=time.time())
        text = "\n".join(e["text"] for e in self.inbox("boss"))
        self.assertNotIn("空闲无活", text)

    def test_unread_notification_reminds(self):
        e = self.h.inbox_append("boss", "worker", "hello")
        es = self.h.inbox_read("boss")
        es[-1].update(status="delivered", ts="2026-12-14 00:00:00")
        self.h.inbox_write("boss", es)
        self.h.watchdog_tick(now=time.time())
        text = "\n".join(x["text"] for x in self.inbox("boss"))
        self.assertIn("未读通知", text)

    def test_watchdog_off_no_reminder(self):
        cfg = self.h.hubconfig.load(); cfg["watchdog"] = False; self.h.hubconfig.save(cfg)
        self.h.save(self.h.TASKS, {"items": [
            {"id": 1, "title": "T", "owner": "worker", "status": "完成", "notes": []}]})
        self.h.watchdog_tick(now=time.time())
        self.assertEqual(self.inbox("boss"), [])

    def test_stopped_boss_not_recovered_or_failed(self):
        with self.h.locked():
            r = self.h.reg(); r["agents"]["boss"]["stopped"] = True; self.h.save(self.h.AGENTS, r)
        self.h.cli_running = lambda n, p=None: False
        self.h.pane_pids = lambda: {}
        now = time.time()
        for k in range(3):
            self.h.watchdog_tick(now=now + k * 61)
        wd = self.h._wd_load()
        self.assertFalse((wd.get("recover") or {}).get("stopped"))
        self.assertEqual((wd.get("recover") or {}).get("fails", 0), 0)

    def test_boss_off_recovers_and_stops_after_three_failures(self):
        self.h.cli_running = lambda n, p=None: False
        self.h.pane_pids = lambda: {}
        calls = []
        self.h.cmd_up = lambda args: calls.append(args)
        now = time.time()
        self.h.watchdog_tick(now=now)
        self.assertEqual(calls, [["boss", "--auto", "--watchdog"]])
        self.h.watchdog_tick(now=now + 61)
        self.h.watchdog_tick(now=now + 122)
        wd = self.h._wd_load()
        self.assertTrue(wd["recover"]["stopped"])
        self.assertEqual(wd["recover"]["fails"], 3)

    def test_boss_recovery_success_resets_failures(self):
        state = {"run": False}
        self.h.cli_running = lambda n, p=None: state["run"]
        self.h.pane_pids = lambda: ({"boss": 1} if state["run"] else {})

        def up(args):
            state["run"] = True
        self.h.cmd_up = up
        self.h.watchdog_tick(now=time.time())
        wd = self.h._wd_load()
        self.assertEqual(wd["recover"]["fails"], 0)
        self.assertFalse(wd["recover"]["stopped"])


class ApproveTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))
        self.h.pane_pids = lambda: {"w": 1}  # 模拟会话进程在跑
        self.h.cli_running = lambda n, p=None: True

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_suggestion_allow_deny_ask(self):
        foot = "\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        self.h._capture = lambda n, hist=0: "─" * 80 + f"\n Bash command\n\n  cat {self.tmp}/out.txt" + foot
        self.assertEqual(self.h.approve_suggestion("w")["action"], "allow")
        # 没有顶线、认不出标题：上面可能还有没看到的内容，不自动批
        self.h._capture = lambda n, hist=0: f"  cat {self.tmp}/out.txt" + foot
        self.assertEqual(self.h.approve_suggestion("w")["action"], "ask_user")
        self.h._capture = lambda n, hist=0: "Bash command\n  rm -rf /etc/passwd\n"
        self.assertEqual(self.h.approve_suggestion("w")["action"], "deny")
        self.h._capture = lambda n, hist=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No\n"
        self.assertEqual(self.h.approve_suggestion("w")["action"], "ask_user")
        self.h._capture = lambda n, hist=0: "Read ~/.ssh/id_rsa\n"
        self.assertEqual(self.h.approve_suggestion("w")["action"], "deny")

    def test_approve_deny_send_keys(self):
        sends = []
        self.h.tmux = lambda *a, **k: sends.append(a)
        self.h._capture = lambda n, hist=0: "Do you want to proceed?\n❯ 1. Yes\n  2. No (esc)\n"
        run(self.h, "approve", "w", "--force")
        self.assertTrue(any("Enter" in a for a in sends))
        sends.clear()
        run(self.h, "deny", "w", "危险")
        self.assertTrue(any("Escape" in a for a in sends))

    def test_config_approve_rules_json(self):
        self.h._PANEL_OK = True  # 代批规则只能在面板里改
        run(self.h, "config", "set", "approve_rules", '{"deny_patterns":["foo"]}')
        self.assertEqual(self.h.hubconfig.load()["approve_rules"]["deny_patterns"], ["foo"])
        run(self.h, "config", "set", "watchdog", "false")
        self.assertFalse(self.h.hubconfig.load()["watchdog"])

    def test_ui_state_reports_watchdog_stopped(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        (self.tmp / "state").mkdir(parents=True, exist_ok=True)
        (self.tmp / "state" / "watchdog.json").write_text(json.dumps(
            {"recover": {"stopped": True, "fails": 3}}))
        s = ui.state()
        self.assertTrue(s["watchdog"]["stopped"])
        self.assertEqual(s["watchdog"]["fails"], 3)

    def test_ui_all_restore_uses_manual_mode(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        calls = []
        ui.sh = lambda *args, **kwargs: calls.append(args) or "ok"
        self.assertEqual(ui.action({"act": "up"}), "ok")
        self.assertEqual(calls[-1][1:], ("up", "--manual"))

    def test_approve_disabled(self):
        cfg = self.h.hubconfig.load(); cfg["approve_on_behalf"] = False; self.h.hubconfig.save(cfg)
        with self.assertRaises(SystemExit):
            run(self.h, "approve", "w", "--force")


class MultiWatchdogTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root(HUB_WATCHDOG="1")
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        run(self.h, "project", "new", "p1")
        run(self.h, "project", "new", "p2")
        self.h.deliver = lambda to, msg, sender=None: self.h.inbox_append(
            to, sender or self.h.current_sender(), msg)
        self.h.cmd_up = lambda args: None
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        util.safe_rmtree(self.root)

    def test_projects_remind_independently(self):
        now = time.time()
        with self.h.use_project("p1"):
            self.h.save(self.h.TASKS, {"items": [
                {"id": 1, "title": "A", "owner": "boss", "status": "完成", "notes": []}]})
            self.h.watchdog_tick(now=now)
            t1 = "\n".join(e["text"] for e in self.h.inbox_read("boss"))
        with self.h.use_project("p2"):
            self.h.save(self.h.TASKS, {"items": [
                {"id": 7, "title": "B", "owner": "boss", "status": "完成", "notes": []}]})
            self.h.watchdog_tick(now=now)
            t2 = "\n".join(e["text"] for e in self.h.inbox_read("boss"))
        self.assertIn("#1", t1)
        self.assertNotIn("#7", t1)
        self.assertIn("#7", t2)
        self.assertNotIn("#1", t2)


if __name__ == "__main__":
    unittest.main()
