"""1.1.18：Claude 当天重置的提示没有日期（resets 11pm (时区)），也要算出恢复时间。"""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import util

SH = ZoneInfo("Asia/Shanghai")


def ts(*a):
    return datetime(*a, tzinfo=SH).timestamp()


class DayResetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = util.load_module(util.ROOT / "hubquota.py")

    def reset(self, text, now):
        return self.q.absolute_reset(text, now)

    def test_later_today_tomorrow_and_minutes(self):
        now = ts(2026, 12, 23, 20, 0)
        self.assertEqual(self.reset("resets 11pm (Asia/Shanghai)", now), ts(2026, 12, 23, 23, 0))
        self.assertEqual(self.reset("resets 2:30am (Asia/Shanghai)", now), ts(2026, 12, 24, 2, 30))
        self.assertEqual(self.reset("resets 12am (Asia/Shanghai)", now), ts(2026, 12, 24, 0, 0))

    def test_just_passed_is_not_pushed_to_tomorrow(self):
        self.assertEqual(self.reset("resets 11pm (Asia/Shanghai)", ts(2026, 12, 23, 23, 5)),
                         ts(2026, 12, 23, 23, 0))
        self.assertEqual(self.reset("resets 11:50pm (Asia/Shanghai)", ts(2026, 12, 24, 0, 5)),
                         ts(2026, 12, 23, 23, 50))   # 跨零点

    def test_dated_format_unchanged_and_bad_input(self):
        now = ts(2026, 12, 23, 20, 0)
        self.assertEqual(self.reset("resets Dec 24 at 2am (Asia/Shanghai)", now), ts(2026, 12, 24, 2, 0))
        for bad in ("resets 13pm (Asia/Shanghai)", "resets 11pm (No/Where)", "resets 11pm", ""):
            self.assertIsNone(self.reset(bad, now), bad)


if __name__ == "__main__":
    unittest.main()
