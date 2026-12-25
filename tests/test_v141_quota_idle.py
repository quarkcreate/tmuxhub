"""1.4.1：因额度停下的会话，额度恢复后要变回空闲，排队的消息要送出去。

真实情况：会话 04:47 因 rate_limit 停下，之后没有新的 hook 事件，屏幕早已空闲，状态却一直是“额度用完”。
"""
import json
import os
import time
import unittest

import util
from test_v1118_delivery import Delivery180Base

LINE = "─" * 60
BAR = ("  5h: 32% (resets 11:30) | 7d: 35% (resets 四 12:00) | Sonnet 5.6 | demo-app | ctx 56%\n"
       "  ⏵⏵ auto mode on (shift+tab to cycle)\n")
BOX = f"{LINE}\n❯ \n{LINE}\n{BAR}"
IDLE = "⏺ 任务已交给总管。\n✻ Cooked for 16m 52s · done 3:53\n" + BOX
BLOCKED = "❯ 继续\n  ⎿  You've hit your session limit · resets 3pm (Asia/Shanghai)\n\n" + BOX
BUSY = "⏺ 好的\n· Perusing… (3s · esc to interrupt)\n" + BOX
ASK = ("⏺ Bash(ls)\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n Esc to cancel · Tab to amend\n")


class Base(Delivery180Base):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.sd = self.h.HOME / "state"
        self.sd.mkdir(parents=True, exist_ok=True)

    def stop(self, ago, detail="error=rate_limit"):
        (self.sd / "a.json").write_text(json.dumps(
            {"state": "off", "since": self.now - ago, "detail": detail}), encoding="utf-8")

    def reset_at(self, t):
        self.h.hubquota._quota_path(self.sd, "a").write_text(json.dumps(
            {"fingerprint": "x", "first_seen": t - 3600, "reset_at": t}), encoding="utf-8")

    def st(self, screen, kind="claude"):
        return self.h.hubstate.detect("a", kind, True, True, lambda h: screen, lambda k, t: False,
                                      self.sd, now=self.now)[0]


class DetectTest(Base):
    def test_known_reset_time(self):
        self.stop(ago=7200)
        self.reset_at(self.now + 600)
        self.assertEqual(self.st(IDLE), "quota", "还没到恢复时间")
        self.reset_at(self.now - 30)
        self.assertEqual(self.st(IDLE), "quota", "刚到点，还在余量里")
        self.reset_at(self.now - 200)
        self.assertEqual(self.st(IDLE), "idle")
        self.assertEqual(self.st(BLOCKED), "idle", "已过恢复时间，屏幕上的是旧报错")

    def test_unknown_reset_time_rechecks_screen(self):
        self.stop(ago=60)
        self.assertEqual(self.st(IDLE), "quota")
        self.stop(ago=400)
        self.assertEqual(self.st(IDLE), "idle")
        self.assertEqual(self.st(IDLE, "ollama"), "idle")

    def test_unknown_reset_time_with_error_on_screen_waits_longer(self):
        self.stop(ago=400)
        self.assertEqual(self.st(BLOCKED), "quota")
        self.stop(ago=1900)
        self.assertEqual(self.st(BLOCKED), "idle")

    def test_record_of_an_earlier_stop_is_not_used(self):
        """额度记录是上一回的（恢复时间早于这次停下），不能当成“早就恢复了”。"""
        self.stop(ago=60)
        self.reset_at(self.now - 9999)
        self.assertEqual(self.st(IDLE), "quota")
        self.stop(ago=400)
        self.assertEqual(self.st(IDLE), "idle")

    def test_only_an_empty_input_box_counts(self):
        self.stop(ago=99999)
        self.reset_at(self.now - 5000)
        for name, screen in (("空白", ""), ("在忙", BUSY), ("等确认", ASK)):
            self.assertNotEqual(self.st(screen), "idle", name)


class DeliverTest(Base):
    def setUp(self):
        super().setUp()
        # 基类把 detect_status 换成了固定“空闲”，这里要走真的判断
        self.h.detect_status = lambda n, a, p=None, **k: (self.st(self.state["screen"]), "", "")
        self.state["screen"] = IDLE
        self.state["on_paste"] = lambda t: self.state.update(screen=f"{LINE}\n❯ {t}\n{LINE}\n{BAR}")
        self.state["on_enter"] = lambda n: self.state.update(screen=IDLE)

    def test_queued_message_goes_out_after_recovery(self):
        self.stop(ago=7200)
        self.reset_at(self.now + 600)
        self.queue("你好")
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste", 0), 0, "额度没恢复，不该送")
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")
        self.reset_at(self.now - 200)
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(self.state.get("paste"), 1, "额度恢复了，排队的消息要送出去")


if __name__ == "__main__":
    unittest.main()
