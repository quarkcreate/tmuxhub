"""1.1.21 面板并发：多项目并发请求不串项目；慢操作时其它快请求 0.1 秒内返回。"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import util


class PanelConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.home = self.root / "fakehome"
        self.home.mkdir(parents=True)
        os.environ["HOME"] = str(self.home)
        (self.root / "backup").mkdir(exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "config.json").write_text(json.dumps({
            "tmp_dir": str(self.root / "tmp"), "backup_dir": str(self.root / "backup"),
            "watchdog": False, "notify": False, "quota_auto_resume": False}))
        projects = {}
        for pname, agents in (("p1", ["p1boss", "p1a"]), ("p2", ["p2boss", "p2a"])):
            home = self.root / "projects" / pname
            (home / "state").mkdir(parents=True)
            (home / "inbox").mkdir(parents=True)
            (home / "log").mkdir(parents=True)
            (home / "state" / "deliverd.pid").write_text("999999")
            (home / "agents.json").write_text(json.dumps(
                {"boss": agents[0], "agents": {n: {"kind": "claude", "model": "x", "cwd": str(self.home)}
                                               for n in agents}}))
            (home / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
            projects[pname] = {"name": pname, "title": pname, "dir": str(home),
                               "session": f"hub-{pname}", "status": "active"}
        (self.root / "projects.json").write_text(json.dumps({"projects": projects}))
        load_env = dict(env, HUB_HOME=str(self.root / "projects" / "p1"),
                        AGENTHUB_ROOT=str(self.root), HUB_BACKUP_DIR=str(self.root / "backup"),
                        HUB_TMP_DIR=str(self.root / "tmp"))
        self.ui = util.load_module(util.ROOT / "ui.py", load_env)
        self.ui.MULTI = True
        self.ui.PROJECT = "p1"
        self.ui.HOME = self.root / "projects" / "p1"
        self.ui.SESSION = "hub-p1"
        self.ui.TOKEN = "tok-222"
        # 快 fake：不启真实 tmux/hub/钥匙串；保留真实 state/queued 的项目路径逻辑
        self.ui.pane_pids = lambda: {}
        self.ui.cli_running = lambda name, pids=None: False
        self.ui.screen = lambda *a, **k: ""
        self.ui.status = lambda name, alive, running, kind, *a, **k: ("idle", "空闲")
        self.ui.deliverd_running = lambda: True
        self.ui.provider_config = lambda pid: {}
        self.ui.provider_key = lambda pid: ""
        self.ui.hubusage.query_balance = lambda *a, **k: {"available": False, "reason": "测试"}
        self.ui.hubusage.status_usage = lambda *a, **k: {}
        self.ui.hubusage.agy_cached = lambda *a, **k: None
        self.ui.hubusage.agy_usage = lambda *a, **k: None
        self.ui.hubvendor.vendor_snapshot = lambda *a, **k: {}
        self.ui.user_inbox_unread = lambda: 0
        self.ui.chief_ui_info = lambda: {"project": "hq", "boss": "", "label": "", "paused": False,
                                         "running": False, "default_paused": False, "manual_paused": False}
        self.ui.chief_hint_ui = lambda info=None: {"show": False, "dismissed": False}
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        self.srv.request_queue_size = 128
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.th.join(timeout=2)
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def _get(self, path, timeout=10):
        req = urllib.request.Request(self.base + path, headers={"X-UI-Token": "tok-222"})
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
            return r.status, data, (time.perf_counter() - t0) * 1000.0

    def test_fifty_concurrent_requests_alternating_projects_never_cross(self):
        def one(i):
            target = "p1" if i % 2 == 0 else "p2"
            code, d, ms = self._get(f"/api/state?project={target}", timeout=15)
            names = sorted(a["name"] for a in d.get("agents", []))
            return target, code, d.get("project"), names

        with ThreadPoolExecutor(max_workers=50) as ex:
            rows = list(ex.map(one, range(50)))
        self.assertEqual(len(rows), 50)
        for target, code, got, names in rows:
            self.assertEqual(code, 200)
            self.assertEqual(got, target, f"请求 {target} 串到 {got}")
            expect = ["p1a", "p1boss"] if target == "p1" else ["p2a", "p2boss"]
            self.assertEqual(names, expect, f"请求 {target} 收到别的项目会话 {names}")

    def test_fast_request_returns_within_100ms_during_slow_operation(self):
        real_state = self.ui.state
        entered = threading.Event()

        def slow_state(*a, **k):
            entered.set()
            time.sleep(0.8)
            return real_state(*a, **k)

        self.ui.state = slow_state
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            slow = pool.submit(self._get, "/api/state?project=p1", 5)
            self.assertTrue(entered.wait(2), "慢请求没有开始")
            code, d, fast_ms = self._get("/api/queued?project=p2&name=p2boss", timeout=5)
            slow_ret = slow.result(timeout=5)
        finally:
            pool.shutdown(wait=True)
        self.assertEqual(code, 200)
        self.assertEqual(d.get("project"), "p2")
        self.assertEqual(slow_ret[0], 200)
        self.assertLess(fast_ms, 100.0, f"慢操作期间快请求耗时 {fast_ms:.1f}ms（应 <100ms）")


if __name__ == "__main__":
    unittest.main()
