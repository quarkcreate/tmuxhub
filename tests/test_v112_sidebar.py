"""1.1.2 左侧项目栏数据：当前项目展开会话、待确认数字、归档、轻量缓存。"""
import json
import os
import unittest

import util


class SidebarPayloadTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        self.h.cmd_project(["new", "p1", "--title", "项目一"])
        self.h.cmd_project(["new", "p2", "--title", "项目二"])
        reg = self.h.projects.load()
        reg["projects"]["p2"]["status"] = "archived"
        self.h.projects.save(reg)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self._orig_pending_cached = self.ui.pending_cached
        self.ui.pending_cached = lambda ttl=2.0: [
            {"project": "p1", "name": "worker", "ask_text": "确认？", "risk": "medium"}]
        self.ui.deliverd_running = lambda: True
        self.ui.pane_pids = lambda: {"boss": 1, "worker": 2}
        self.ui.cli_running = lambda name, pids=None: True
        self.ui.status = lambda name, alive, running, kind, *args, **kwargs: (
            ("busy", "忙") if name == "worker" else ("idle", "空闲"))
        with self.h.use_project("p1"):
            self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
                "boss": {"kind": "claude", "model": "x", "cwd": str(self.root)},
                "worker": {"kind": "claude", "model": "x", "cwd": str(self.root)}}})

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_sidebar_shape_and_current_agents(self):
        with self.ui.use_project("p1"):
            d = self.ui.sidebar_payload()
        self.assertTrue(d["multi"])
        self.assertEqual(d["project"], "p1")
        self.assertTrue(d["hq"])
        self.assertEqual([p["name"] for p in d["projects"]], ["p1"])
        p1 = d["projects"][0]
        self.assertEqual(p1["pending"], 1)
        self.assertEqual(p1["statuses"], ["idle", "busy"])
        self.assertEqual([a["name"] for a in p1["agents"]], ["boss", "worker"])
        self.assertEqual([p["name"] for p in d["archived"]], ["p2"])
        # 非当前项目不展开会话名
        self.assertEqual(d["hq"]["agents"], [])

    def test_quota_sessions_for_sidebar_tag(self):
        # 1.1.17：额度用完的会话带 name/label/reset_at，供侧栏项目行小标签写“会话名 额度用完 · HH:MM 恢复”
        self.ui.status = lambda name, alive, running, kind, *args, **kw: (
            ("quota", "额度用完") if name == "worker" else ("idle", "空闲"))
        self.ui.hubquota.quota_info = lambda state_dir, name, *a, **k: (
            {"reset_at": 1797929480.0} if name == "worker" else {})
        ap = self.root / "projects" / "p1" / "agents.json"
        reg = json.loads(ap.read_text())
        reg["agents"]["worker"]["label"] = "reviewer"
        ap.write_text(json.dumps(reg, ensure_ascii=False))
        with self.ui.use_project("p1"):
            d = self.ui.sidebar_payload()
        p1 = d["projects"][0]
        self.assertEqual(p1["quota"], 1)
        self.assertEqual(p1["quota_sessions"], [{"name": "worker", "label": "reviewer", "reset_at": 1797929480.0}])
        # 没有额度用完的会话时是空列表（前端据此不显示小标签）
        self.ui.status = lambda name, alive, running, kind, *args, **kw: ("idle", "空闲")
        with self.ui.use_project("p1"):
            d2 = self.ui.sidebar_payload()
        self.assertEqual(d2["projects"][0]["quota_sessions"], [])
        self.assertEqual(d2["projects"][0]["quota"], 0)

    def test_pending_cache_reuses_result(self):
        n = [0]
        self.ui.pending_cached = self._orig_pending_cached
        self.ui.pending_items = lambda: (n.__setitem__(0, n[0] + 1) or [{"x": 1}])
        self.ui._PENDING_CACHE["ts"] = 0
        self.assertEqual(self.ui.pending_cached(ttl=60), [{"x": 1}])
        self.assertEqual(self.ui.pending_cached(ttl=60), [{"x": 1}])
        self.assertEqual(n[0], 1)


if __name__ == "__main__":
    unittest.main()
