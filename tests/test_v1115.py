import contextlib
import io
import os
import unittest

import util


def run(module, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        module.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class InboxCancelTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.inbox_append("a", "s", "m1")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def cancel(self, *args):
        return run(self.h, "inbox", *args)

    def test_cancel_by_id_prefix_only_cancels_queued_and_keeps_record(self):
        es = self.h.inbox_read("a")
        es[0]["text"] = "m1"
        self.h.inbox_write("a", es)
        m1 = es[0]["id"]
        m2 = self.h.inbox_append("a", "s", "m2")["id"]
        m3 = self.h.inbox_append("a", "s", "m3")["id"]
        es = self.h.inbox_read("a")
        for e in es:
            if e["id"] == m2:
                e["status"] = "delivered"
                e["delivered_ts"] = "2026-12-19 00:00:00"
        self.h.inbox_write("a", es)
        out = self.cancel("a", "cancel", m1[:6])
        self.assertIn("已作废 1 条", out)
        self.assertIn(m1, out)
        es = self.h.inbox_read("a")
        self.assertEqual(len(es), 3)  # 不删除记录
        by = {e["id"]: e for e in es}
        self.assertEqual(by[m1]["status"], "cancelled")
        self.assertTrue(by[m1].get("cancelled_ts"))
        self.assertEqual(by[m2]["status"], "delivered")
        self.assertEqual(by[m3]["status"], "queued")
        # delivered 的不能取消
        out2 = self.cancel("a", "cancel", m2[:6])
        self.assertIn("没有匹配的排队消息", out2)
        self.assertEqual({e["id"]: e["status"] for e in self.h.inbox_read("a")}[m2], "delivered")
        # 不存在 id 不报错
        self.assertIn("没有匹配的排队消息", self.cancel("a", "cancel", "zzzzzz"))

    def test_cancel_by_before_date_and_cli_agent_name(self):
        self.h.inbox_write("a", [])
        old = self.h.inbox_append("a", "s", "old", ts="2026-12-19 23:59:59")["id"]
        newer = self.h.inbox_append("a", "s", "new", ts="2026-12-21 10:00:00")["id"]
        saved = os.environ.get("HUB_AGENT")
        os.environ["HUB_AGENT"] = "a"
        try:
            out = self.cancel("cancel", "--before", "2026-12-20")
        finally:
            if saved is None:
                os.environ.pop("HUB_AGENT", None)
            else:
                os.environ["HUB_AGENT"] = saved
        self.assertIn("已作废 1 条", out)
        by = {e["id"]: e for e in self.h.inbox_read("a")}
        self.assertEqual(by[old]["status"], "cancelled")
        self.assertEqual(by[newer]["status"], "queued")
        out2 = self.cancel("a", "cancel", "--before=2026-12-22")
        self.assertIn("已作废 1 条", out2)
        self.assertEqual({e["id"]: e["status"] for e in self.h.inbox_read("a")}[newer], "cancelled")

    def test_cancel_usage_and_bad_date(self):
        for args in (("a", "cancel"), ("a", "cancel", "--before"),
                     ("a", "cancel", "--before", "not-a-date"),
                     ("a", "cancel", "--bogus")):
            with self.subTest(args=args):
                with self.assertRaises(SystemExit):
                    self.cancel(*args)


class PanelOriginTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--cwd", str(self.tmp))
        self._saved_origin = os.environ.pop("HUB_PANEL_ORIGIN", None)
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        if self._saved_origin is None:
            os.environ.pop("HUB_PANEL_ORIGIN", None)
        else:
            os.environ["HUB_PANEL_ORIGIN"] = self._saved_origin
        util.safe_rmtree(self.tmp)

    def test_deliver_marks_panel_source_only_from_panel_entry(self):
        e1 = self.h.deliver("a", "hi", sender="main/我")
        self.assertNotEqual(e1.get("source"), "panel")
        self.assertFalse(self.h._is_user_message(e1))
        os.environ["HUB_PANEL_ORIGIN"] = "1"  # 会话自己也能设这个变量：光有它不算
        self.assertFalse(self.h._is_user_message(self.h.deliver("a", "hi", sender="main/我", extra={"source": "panel"})))
        util.panel_secret(self.tmp); self.h._PANEL_OK = True  # 面板交过口令
        e2 = self.h.deliver("a", "hi", sender="main/我", extra={"source": "panel"})
        self.assertEqual(e2.get("source"), "panel")
        self.assertTrue(self.h._is_user_message(e2))
        e3 = self.h.deliver("a", "hi", sender="main/coder", extra={"source": "panel"})
        self.assertEqual(e3.get("source"), "panel")
        self.assertFalse(self.h._is_user_message(e3))

    def test_spoofed_wo_without_marker_is_not_user_message(self):
        spoof = self.h.inbox_append("a", "我", "/compact")
        self.assertFalse(self.h._is_user_message(spoof))
        self.assertFalse(self.h._direct_slash_message(spoof))
        self.assertFalse(self.h._direct_slash_message(self.h.inbox_append("a", "我", "/compact", extra={"source": "panel"})))
        util.panel_secret(self.tmp)
        marked = self.h.inbox_append("a", "我", "/compact", extra=util.FROM_PANEL)
        self.assertTrue(self.h._is_user_message(marked))
        self.assertTrue(self.h._direct_slash_message(marked))

    def test_quota_bypass_requires_panel_marker(self):
        h = self.h
        h.pane_pids = lambda: {"a": 1}
        h.cli_running = lambda n, p=None: True
        h.detect_status = lambda n, a, p=None: ("quota", "", "")
        h._capture = lambda n, history=0: ""
        sent = []
        h.tmux = lambda *a, **k: sent.append(a) or type("R", (), {"returncode": 0, "stdout": ""})()
        h.inbox_append("a", "我", "伪装用户消息")
        h.deliver_pass(confirm_sec=0)
        self.assertFalse(any(x[0] == "paste-buffer" for x in sent), sent)
        util.panel_secret(self.tmp)
        h.inbox_append("a", "我", "真人用户消息", extra=util.FROM_PANEL)
        h.deliver_pass(confirm_sec=0)
        self.assertTrue(any(x[0] == "paste-buffer" for x in sent), sent)


class UIPanelOriginEnvTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_hub_env_panel_flag_and_send_raw(self):
        self.assertNotIn("HUB_PANEL_ORIGIN", self.ui.hub_env())
        self.assertEqual(self.ui.hub_env(panel=True).get("HUB_PANEL_ORIGIN"), "1")
        calls = []
        orig = self.ui.sh
        self.ui.sh = lambda *a, **k: calls.append((a, k)) or ""
        try:
            self.ui.send_raw("a", "hello")
        finally:
            self.ui.sh = orig
        self.assertEqual(calls[-1][0][1:], ("send", "a", "hello"))
        self.assertTrue(calls[-1][1].get("panel"))


if __name__ == "__main__":
    unittest.main()
