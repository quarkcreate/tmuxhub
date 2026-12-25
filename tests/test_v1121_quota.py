"""1.1.21 额度到点续跑：90 秒余量、codex 钟点解析、同恢复时间有限重试、旧额度屏不扣普通消息。"""
import json
import os
import subprocess
import time
import unittest
from datetime import datetime
from pathlib import Path

import util


def local_ts(y, mo, d, h, mi, s=0):
    return time.mktime(datetime(y, mo, d, h, mi, s).timetuple())


CODEX_TEXT = "■ You’ve hit your usage limit. Upgrade to Pro … or try again at 10:39 PM."


class CodexClockResetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = util.load_module(util.ROOT / "hubquota.py")

    def test_incident_just_passed_is_today_not_tomorrow(self):
        # 22:39:01 看到 10:39 PM：刚过 1 秒，算刚到点，不能推成第二天
        now = local_ts(2026, 12, 23, 22, 39, 1)
        self.assertAlmostEqual(self.q.codex_reset(CODEX_TEXT, now),
                               local_ts(2026, 12, 23, 22, 39), delta=1)
        # 10 分钟内仍按刚到点
        now2 = local_ts(2026, 12, 23, 22, 48, 0)
        self.assertAlmostEqual(self.q.codex_reset(CODEX_TEXT, now2),
                               local_ts(2026, 12, 23, 22, 39), delta=1)

    def test_midnight_and_ampm(self):
        # 跨零点：00:05 看 11:50 PM（15 分钟前）→ 前一天 23:50，不是今晚
        t = "try again at 11:50 PM"
        self.assertAlmostEqual(self.q.codex_reset(t, local_ts(2026, 12, 24, 0, 5)),
                               local_ts(2026, 12, 23, 23, 50), delta=1)
        # 23:59 看 12:05 AM → 第二天 00:05
        self.assertAlmostEqual(self.q.codex_reset("try again at 12:05 AM", local_ts(2026, 12, 23, 23, 59)),
                               local_ts(2026, 12, 24, 0, 5), delta=1)
        # 下午/上午
        self.assertAlmostEqual(self.q.codex_reset("try again at 3:34 PM", local_ts(2026, 12, 23, 13, 0)),
                               local_ts(2026, 12, 23, 15, 34), delta=1)
        self.assertAlmostEqual(self.q.codex_reset("try again at 3:34 AM", local_ts(2026, 12, 23, 13, 0)),
                               local_ts(2026, 12, 24, 3, 34), delta=1)

    def test_truly_next_day(self):
        # 05:00 看 3:34 AM（1 小时 26 分前）→ 真的是第二天
        self.assertAlmostEqual(self.q.codex_reset("try again at 3:34 AM", local_ts(2026, 12, 23, 5, 0)),
                               local_ts(2026, 12, 24, 3, 34), delta=1)
        self.assertAlmostEqual(self.q.codex_reset("try again at 10:39 AM", local_ts(2026, 12, 23, 20, 0)),
                               local_ts(2026, 12, 24, 10, 39), delta=1)

    def test_quota_status_codex_does_not_push_incident_to_next_day(self):
        root, env = util.isolated_root()
        try:
            state = root / "state"
            now = local_ts(2026, 12, 23, 22, 35)
            info = self.q.quota_status("codex", CODEX_TEXT, state, "c", now=now)
            self.assertAlmostEqual(info["reset_at"], local_ts(2026, 12, 23, 22, 39), delta=1)
            # 22:39:01 仍是同一恢复时间，不能改写成第二天
            info2 = self.q.quota_status("codex", CODEX_TEXT, state, "c",
                                        now=local_ts(2026, 12, 23, 22, 39, 1))
            self.assertAlmostEqual(info2["reset_at"], local_ts(2026, 12, 23, 22, 39), delta=1)
        finally:
            util.safe_rmtree(root)


class ResumeGraceRetryTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ.update({"HUB_QUOTA_RESUME": "1", "HUB_NOTIFY": "0", "HUB_DELIVERD_AUTO": "0"})
        self.h = util.load_hub(env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.now_before = local_ts(2026, 12, 23, 22, 35)
        self.reset = local_ts(2026, 12, 23, 22, 39)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.reset - 120))
        self.h.save(self.h.AGENTS, {"boss": "worker", "agents": {
            "worker": {"kind": "codex", "model": "x", "cwd": str(self.tmp),
                       "session_id": "11111111-2222-3333-4444-555555555555"}}})
        self.h.save(self.h.TASKS, {"next": 2, "items": [
            {"id": 1, "title": "继续", "owner": "worker", "status": "进行中",
             "created": stamp, "notes": []}]})
        self.sent = []
        self.notices = []
        self.tmux_calls = []
        self.screen = CODEX_TEXT
        self.running = True
        self.h.pane_pids = lambda: {"worker": 123}
        self.h.cli_running = lambda name, pids=None: self.running
        self.h._capture = lambda name, history=0: self.screen
        self.h.tmux = lambda *a, **k: (self.tmux_calls.append(a),
                                       subprocess.CompletedProcess(a, 1, "", ""))[1]
        self.h.deliver = self._deliver
        self.h.notify_now = lambda eid, project, text: self.notices.append(text)

        def init_quota():
            self.h.hubquota.quota_status("codex", CODEX_TEXT, self.h.HOME / "state", "worker",
                                         now=self.now_before)
        init_quota()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _deliver(self, to, msg, sender=None, extra=None):
        self.sent.append((to, msg, sender, extra))
        return {"id": "x"}

    def test_waits_90s_grace_after_reset(self):
        self.assertEqual(self.h.resume_tick(now=self.reset + 89), [])
        self.assertEqual(self.sent, [])
        acts = self.h.resume_tick(now=self.reset + 90)
        self.assertEqual(acts, [("worker", 1, "sent")], acts)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("额度已恢复，请继续任务 #1", self.sent[0][1])
        qi = self.h.hubquota.quota_info(self.h.HOME / "state", "worker")
        self.assertEqual(qi.get("resume_attempts"), 1)

    def test_retries_same_reset_time_with_spacing_and_cap_then_notifies(self):
        t0 = self.reset + 90
        self.assertEqual(self.h.resume_tick(now=t0), [("worker", 1, "sent")])
        self.notices.clear()  # 首次成功通知已有；后面只看是否重复/耗尽通知
        # 同恢复时间但报错文字略有变化（fingerprint 变）也不能把次数清零
        self.screen = "■ You've hit your usage limit. Upgrade to Plus … but try again at 10:39 PM."
        self.assertEqual(self.h.resume_tick(now=t0 + self.h.hubquota.RESUME_RETRY_SEC - 1), [])
        self.assertEqual(len(self.sent), 1)
        t1 = t0 + self.h.hubquota.RESUME_RETRY_SEC
        self.assertEqual(self.h.resume_tick(now=t1), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 2)
        t2 = t1 + self.h.hubquota.RESUME_RETRY_SEC
        self.assertEqual(self.h.resume_tick(now=t2), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 3)
        # 用完 3 次：停下并通知用户一次
        self.assertEqual(self.h.resume_tick(now=t2 + 1), [])  # 第 3 次刚发出，还没回音，不能急着报没恢复
        t3 = t2 + self.h.hubquota.RESUME_RETRY_SEC
        acts = self.h.resume_tick(now=t3)
        self.assertNotIn("sent", [a[2] for a in acts])
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(len(self.notices), 1, self.notices)
        self.assertIn("停止自动续跑", self.notices[0])
        q = self.h.hubquota.quota_info(self.h.HOME / "state", "worker")
        self.assertTrue(q.get("resume_exhausted"))
        self.assertEqual(q.get("resume_attempts"), 3)
        # 之后无论过多久都不再重发、不再重复通知
        self.assertEqual(self.h.resume_tick(now=t3 + self.h.hubquota.RESUME_RETRY_SEC * 3), [])
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(len(self.notices), 1)
        # 没有按任何付费/升级选项键（codex 路径也不会按键）
        self.assertFalse(any(a and a[0] == "send-keys" for a in self.tmux_calls))

    def test_recovered_screen_stops_retries_without_notice(self):
        t0 = self.reset + 90
        self.assertEqual(self.h.resume_tick(now=t0), [("worker", 1, "sent")])
        self.notices.clear()
        self.screen = "❯ 普通空闲画面"
        self.assertEqual(self.h.resume_tick(now=t0 + self.h.hubquota.RESUME_RETRY_SEC), [])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.notices, [])

    def test_real_codex_screen_old_error_above_new_output(self):
        q = self.h.hubquota
        s = (Path(__file__).parent / "sample_codex_quota_again.txt").read_text()  # 真屏幕：续跑后又撞额度
        self.assertTrue(q.blocked_now("codex", s))
        cut = s.index("────")
        for out in ("› [来自 系统] 额度已恢复，请继续任务 #1\n\n",
                    "› [来自 系统] 继续\n\n• Working (12s • esc to interrupt)\n\n",
                    "› [来自 系统] 继续\n\n" + "• 第几步已完成\n" * 60):
            t = s[:cut] + "\n" + out + s[cut:]
            self.assertTrue(q.quota("codex", t))
            self.assertFalse(q.blocked_now("codex", t), out[:40])
        self.assertEqual(self.h.resume_tick(now=self.reset + 90), [("worker", 1, "sent")])
        self.notices.clear()
        self.screen = s[:cut] + "\n› [来自 系统] 继续\n\n• 做完了\n\n" + s[cut:]  # 续跑成功，旧报错还在上面
        for i in range(1, 6):
            self.assertEqual(self.h.resume_tick(now=self.reset + 90 + i * q.RESUME_RETRY_SEC), [])
        self.assertEqual((len(self.sent), self.notices), (1, []))
        self.screen = s  # 又撞上：上一条还排着队就不叠，送出去了才再试
        e = self.h.inbox_append("worker", "系统", "续跑", extra={"quota_resume": True})
        t = self.reset + 90 + 6 * q.RESUME_RETRY_SEC
        self.assertEqual(self.h.resume_tick(now=t), [])
        self.h.inbox_write("worker", [dict(e, status="delivered")])
        self.assertEqual(self.h.resume_tick(now=t), [("worker", 1, "sent")])

    def test_slash_command_under_error_is_not_progress(self):
        from test_v11_resume import rate_limit_screen
        q = self.h.hubquota
        self.assertTrue(q.blocked_now("claude", rate_limit_screen()))  # claude 自己打的 /rate-limit-options 和菜单
        err = "  ⎿  You've hit your session limit · resets 3pm (Asia/Shanghai)\n"
        box = "\n──── a ─\n❯ \n────────\n"
        for cmd in ("/rate-limit-options", "/status"):
            self.assertTrue(q.blocked_now("claude", err + f"❯ {cmd}\n  ⎿  Cancelled\n" + box), cmd)
        self.assertFalse(q.blocked_now("claude", err + "❯ /rate-limit-options\n  ⎿  Cancelled\n❯ 继续\n⏺ 好的\n" + box))

    def test_new_reset_time_is_new_cycle(self):
        t0 = self.reset + 90
        self.assertEqual(self.h.resume_tick(now=t0), [("worker", 1, "sent")])
        # 新的恢复时间（下一周期）重置次数，但同样要等到点+余量
        new_reset = local_ts(2026, 12, 23, 23, 39)
        new_screen = "■ You've hit your usage limit. Upgrade to Plus … or try again at 11:39 PM."
        self.h.hubquota.quota_status("codex", new_screen, self.h.HOME / "state",
                                     "worker", now=new_reset - 300)
        self.screen = new_screen
        self.assertEqual(self.h.resume_tick(now=new_reset + 89), [])
        self.assertEqual(self.h.resume_tick(now=new_reset + 90), [("worker", 1, "sent")])
        self.assertEqual(len(self.sent), 2)


class QuotaDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.h.CMDS["add"](["a", "claude", "--cwd", str(self.tmp)])
        self.state = self.h.HOME / "state"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _queue(self):
        e = self.h.inbox_append("a", "b", "会话之间的普通消息")
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("quota", "", "")
        self.h._capture = lambda n, history=0: "#" + e["id"][:6]
        self.sent_tmux = []
        self.h.tmux = lambda *a, **k: (self.sent_tmux.append(a),
                                       type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())[1]
        return e

    def _quota(self, reset_offset):
        now = time.time()
        reset = now + reset_offset
        sec = max(0, int(reset - now))
        # 用固定 reset_at 更直接的文本：Resets in Ns
        text = f"⚠ Individual quota reached. Resets in {sec + 1}s"
        self.h.hubquota.quota_status("agy", text, self.state, "a", now=now)
        # 让记录里的 reset_at 精确到过去/未来
        p = self.state / "a.quota.json"
        d = json.loads(p.read_text())
        d["reset_at"] = reset
        p.write_text(json.dumps(d))
        self.quota_text = text
        return reset

    def _pasted(self):
        return any(a and a[0] == "paste-buffer" for a in self.sent_tmux)

    def test_ordinary_message_blocked_before_reset_even_with_quota(self):
        self._queue()
        reset = self._quota(3600)
        self.assertGreater(reset, time.time())
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(self._pasted(), self.sent_tmux)
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")

    def test_still_limited_after_reset_does_not_drain_the_queue(self):
        self._queue()
        self._quota(-600)
        self.h.hubquota.mark_quota_attempt(self.state, "a", now=time.time() - 5)  # 刚试过一条，又被拒
        r = self.h.reg(); r["agents"]["a"]["kind"] = "agy"; self.h.save(self.h.AGENTS, r)
        self.h._capture = lambda n, history=0: self.quota_text + "\n> "
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(self._pasted(), self.sent_tmux)

    def test_still_showing_error_after_reset_tries_one_message(self):
        e1 = self._queue()
        self.h.inbox_append("a", "b", "第二条")
        r = self.h.reg(); r["agents"]["a"]["kind"] = "agy"; self.h.save(self.h.AGENTS, r)
        self._quota(-30)  # 刚过 30 秒，余量没到
        self.h._capture = lambda n, history=0: self.quota_text + "\n> "
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(self._pasted(), self.sent_tmux)
        self._quota(-600)  # 没挂任务、不会自动续跑：放一条试试，第二条等结果
        self.h.deliver_pass(confirm_sec=0)
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(sum(1 for a in self.sent_tmux if a and a[0] == "paste-buffer"), 1, self.sent_tmux)
        self.assertEqual([bool(x.get("sent_ts")) for x in self.h.inbox_read("a")], [True, False])
        self.assertEqual(self.h.inbox_read("a")[0]["id"], e1["id"])

    def test_ordinary_message_delivers_when_only_old_error_remains(self):
        e = self._queue()
        self._quota(-600)  # 恢复时间已过
        r = self.h.reg(); r["agents"]["a"]["kind"] = "agy"; self.h.save(self.h.AGENTS, r)
        self.h._capture = lambda n, history=0: self.quota_text + "\n> 继续\n● 做完了\n#" + e["id"][:6] + "\n> "
        self.h.hubquota.mark_quota_attempt(self.state, "a", now=time.time() - 5)
        # 旧逻辑 attempted_at 会让 quota_status 继续报 quota；新投递判断应放行普通消息
        self.assertTrue(self.h.hubquota.quota_status(
            "agy", self.quota_text, self.state, "a", now=time.time())["quota"])
        self.h.deliver_pass(confirm_sec=0)
        self.assertTrue(self._pasted(), self.sent_tmux)
        ent = self.h.inbox_read("a")[0]
        self.assertTrue(ent.get("status") == "delivered" or ent.get("sent_ts"), ent)

    def test_ordinary_message_still_blocked_when_reset_unknown(self):
        self._queue()
        # 没有 reset_at 的旧错误仍按旧规则处理（不能乱发）
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(self._pasted(), self.sent_tmux)

    def test_old_attempt_does_not_bypass_future_reset_time(self):
        self._queue()
        self._quota(3600)
        p = self.state / "a.quota.json"
        d = json.loads(p.read_text())
        d["attempted_at"] = time.time() - self.h.hubquota.RETRY_SEC - 10
        p.write_text(json.dumps(d))
        # 恢复时间还没到：即使有过很久以前的尝试记录，也不能算已到点
        self.assertTrue(self.h.hubquota.quota_status(
            "agy", self.quota_text, self.state, "a", now=time.time())["quota"])
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(self._pasted(), self.sent_tmux)


if __name__ == "__main__":
    unittest.main()
