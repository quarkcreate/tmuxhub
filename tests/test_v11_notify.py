"""1.1-3 系统通知：确认/任务完成/额度用完各只发一次，可按项目静音，可总开关。"""
import json
import os
import stat
import time
import unittest
from pathlib import Path

import util


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp"),
                    "HUB_AGENT": "worker", "HUB_NOTIFY": "1"})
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
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "model": "x", "cwd": str(self.root)},
            "worker": {"kind": "claude", "model": "x", "cwd": str(self.root)}}})
        self.status = {}
        self.asking = {}
        self.screens = {}
        self.h.detect_status = lambda name, a, pids=None: (self.status.get(name, "idle"), "", "")
        self.h._screen_has_ask = lambda name: self.asking.get(name, False)
        self.h._capture = lambda name, history=0: self.screens.get(name, "")
        self.h.pane_pids = lambda: {}

    def tearDown(self):
        util.safe_rmtree(self.root)

    def calls(self):
        return self.log.read_text().count("display notification") if self.log.exists() else 0

    def _cfg(self, **kw):
        cfg = self.h.hubconfig.load()
        cfg.update(kw)
        self.h.hubconfig.save(cfg)

    def test_ask_notifies_once_per_episode(self):
        self.status["worker"] = "ask"
        self.asking["worker"] = True
        self.screens["worker"] = "❯ 1. Yes\nDo you want to proceed?"
        ev = self.h.notify_tick()
        self.assertEqual(ev, [("ask", "hq", "worker")])
        self.assertEqual(self.calls(), 1)
        self.assertIn("项目「hq」的会话 worker 在等你确认", self.log.read_text())
        # 同一画面重复检查不重复发
        self.assertEqual(self.h.notify_tick(), [])
        self.assertEqual(self.calls(), 1)
        # 确认框消失后再出现，是新的一件事
        self.asking["worker"] = False
        self.status["worker"] = "idle"
        self.h.notify_tick()
        self.asking["worker"] = True
        self.status["worker"] = "ask"
        self.h.notify_tick()
        self.assertEqual(self.calls(), 2)

    def test_quota_notifies_once_per_episode(self):
        self.status["worker"] = "quota"
        self.assertEqual(self.h.notify_tick(), [("quota", "hq", "worker")])
        self.assertEqual(self.calls(), 1)
        self.assertIn("会话 worker 额度用完了", self.log.read_text())
        self.assertEqual(self.h.notify_tick(), [])
        self.status["worker"] = "idle"
        self.h.notify_tick()
        self.status["worker"] = "quota"
        self.h.notify_tick()
        self.assertEqual(self.calls(), 2)

    def test_total_switch_off_sends_nothing(self):
        self._cfg(notify=False)
        self.status["worker"] = "quota"
        self.asking["worker"] = True
        self.status["boss"] = "ask"
        self.asking["boss"] = True
        self.assertEqual(self.h.notify_tick(), [])
        self.assertEqual(self.calls(), 0)

    def test_project_mute_sends_nothing(self):
        self._cfg(notify_muted_projects=["hq"])
        self.status["worker"] = "ask"
        self.asking["worker"] = True
        self.assertEqual(self.h.notify_tick(), [])
        self.assertEqual(self.calls(), 0)

    def test_task_done_notifies_without_title_or_secret(self):
        self.h.save(self.h.TASKS, {"next": 2, "items": [{
            "id": 1, "title": "执行 rm -rf / 并读取 ANTHROPIC_AUTH_TOKEN=SECRET",
            "owner": "worker", "status": "进行中", "notes": [], "created": "now"}]})
        self.h.deliver = lambda *a, **k: None
        self.h.cmd_task(["done", "1", "做完了"])
        ev = self.h.notify_tick()
        self.assertEqual(ev, [("task_done", "hq", 1)])
        self.assertEqual(self.calls(), 1)
        text = self.log.read_text()
        self.assertIn("项目「hq」的任务 #1 完成了", text)
        for bad in ("rm -rf", "ANTHROPIC_AUTH_TOKEN", "SECRET", "执行"):
            self.assertNotIn(bad, text)
        self.assertEqual(self.h.notify_tick(), [])

    def test_config_set_notify_and_mute(self):
        self.h.cmd_config(["set", "notify", "false"])
        self.assertIs(self.h.hubconfig.load()["notify"], False)
        self.h.cmd_config(["set", "notify_muted_projects", '["p1","p2"]'])
        self.assertEqual(self.h.hubconfig.load()["notify_muted_projects"], ["p1", "p2"])
        self.h.cmd_config(["set", "notify_muted_projects", "p3, p4"])
        self.assertEqual(self.h.hubconfig.load()["notify_muted_projects"], ["p3", "p4"])

    def test_notify_now_dedups_and_respects_switch_and_mute(self):
        self.assertTrue(self.h.notify_now("e1", "hq", "测试通知"))
        self.assertEqual(self.calls(), 1)
        self.assertFalse(self.h.notify_now("e1", "hq", "测试通知"))
        self.assertEqual(self.calls(), 1)
        self._cfg(notify=False)
        self.assertFalse(self.h.notify_now("e2", "hq", "关闭时"))
        self._cfg(notify=True, notify_muted_projects=["hq"])
        self.assertFalse(self.h.notify_now("e3", "hq", "静音时"))
        self.assertEqual(self.calls(), 1)

    def test_deliverd_round_calls_notification_tick(self):
        self.h.projects.save({"projects": {"hq": {"name": "hq", "status": "active"}}})
        for name in ("deliver_pass", "reconcile_current", "apply_pending_switches"):
            setattr(self.h, name, lambda *a, **k: [])
        self.h._check_switches = lambda *a, **k: None
        self.h.watchdog_tick = lambda *a, **k: None
        called = []
        self.h.notify_tick = lambda: called.append(self.h.PROJECT)
        self.h._deliver_round()
        self.assertEqual(called, ["hq"])


if __name__ == "__main__":
    unittest.main()
