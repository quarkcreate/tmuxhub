"""1.1.21 性能返工：会话按键串行、项目动作锁、可见屏幕、缓存版本号。"""
import json
import os
import threading
import time
import types
import subprocess
import unittest
from pathlib import Path

import util

HERE = Path(__file__).parent


class SingleBase(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        backup = self.tmp / "backup"
        tmpdir = self.tmp / "tmp"
        backup.mkdir(exist_ok=True)
        tmpdir.mkdir(exist_ok=True)
        env.update({"HUB_BACKUP_DIR": str(backup), "HUB_TMP_DIR": str(tmpdir),
                    "AGENTHUB_ROOT": str(self.tmp)})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        (self.tmp / "config.json").write_text(json.dumps({
            "tmp_dir": str(tmpdir), "backup_dir": str(backup),
            "watchdog": False, "notify": False, "quota_auto_resume": False}))
        (self.tmp / "state").mkdir(exist_ok=True)
        (self.tmp / "log").mkdir(exist_ok=True)
        (self.tmp / "inbox").mkdir(exist_ok=True)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.known_agent = lambda n: True
        self.ui.agent_exited = lambda n: False  # 假会话没有真进程，当作在跑
        self.ui.deliverd_running = lambda: True
        self.ui.chief_ui_info = lambda: {"project": "hq", "boss": "", "label": "", "paused": False,
                                         "running": False, "default_paused": False, "manual_paused": False}
        self.ui.chief_hint_ui = lambda info=None: {"show": False, "dismissed": False}
        self.ui.user_inbox_unread = lambda: 0
        self.ui.provider_config = lambda pid: {}
        self.ui.provider_key = lambda pid: ""
        self.ui.hubusage.query_balance = lambda *a, **k: {"available": False, "reason": "test"}
        self.ui.hubusage.status_usage = lambda *a, **k: {}
        self.ui.hubusage.agy_cached = lambda *a, **k: None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)


class SessionLockTest(SingleBase):
    DIALOG = "─" * 60 + "\n Bash command\n\n ls\n\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n\n esc to cancel"
    NEXT = "Pick one\n ◆ Approve\n\n  Press enter to confirm or esc to cancel"

    def _term(self):
        state = {"text": self.DIALOG}
        lock = threading.Lock()
        cond = threading.Condition()
        arrived = [0]
        snap_done = [0]
        snap = threading.local()
        enters = []

        def screen(name, history=0, fresh=False):
            cached = getattr(snap, "text", None)
            if cached is not None:
                return cached
            with cond:
                arrived[0] += 1
                if arrived[0] == 1:
                    cond.wait_for(lambda: arrived[0] >= 2, timeout=0.5)
                snap.text = state["text"]
                snap_done[0] += 1
                if arrived[0] >= 2:
                    cond.notify_all()
                    cond.wait_for(lambda: snap_done[0] >= 2, timeout=0.5)
            return snap.text

        def tmux(*a):
            key = a[-1]
            with lock:
                if key == "Enter":
                    enters.append(1)
                    if len(enters) == 1:
                        state["text"] = self.NEXT
            return types.SimpleNamespace(returncode=0, stdout="")

        return screen, tmux, enters

    def test_concurrent_approve_same_session_presses_only_once(self):
        screen, tmux, enters = self._term()
        self.ui.screen = screen
        self.ui.tmux = tmux
        barrier = threading.Barrier(2)
        out = []

        def one():
            barrier.wait()
            out.append(self.ui.action({"act": "approve", "name": "w"}))

        ts = [threading.Thread(target=one) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(3)
        self.assertEqual(len(enters), 1, f"两个并发允许按了 {len(enters)} 次回车 out={out} enters={enters}")
        self.assertEqual(sum(1 for x in out if x.startswith("已代为确认")), 1, out)

    def test_key_waits_for_approve_on_same_session(self):
        entered = threading.Event()
        release = threading.Event()
        keys = []

        def screen(name, history=0, fresh=False):
            if not entered.is_set():
                entered.set()
                release.wait(2)
            return self.DIALOG

        def tmux(*a):
            keys.append(a[-1])
            return types.SimpleNamespace(returncode=0, stdout="")

        self.ui.screen = screen
        self.ui.tmux = tmux
        approve = threading.Thread(target=lambda: self.ui.action({"act": "approve", "name": "w"}))
        approve.start()
        self.assertTrue(entered.wait(1))
        key_done = threading.Event()

        def press():
            self.ui.action({"act": "key", "name": "w", "key": "enter"})
            key_done.set()

        kt = threading.Thread(target=press)
        kt.start()
        time.sleep(0.15)
        self.assertFalse(key_done.is_set(), "按键没有等同一会话的允许结束")
        release.set()
        approve.join(2)
        kt.join(2)
        self.assertTrue(key_done.is_set())
        self.assertIn("Enter", keys)


class ProjectActionLockTest(SingleBase):
    def test_same_project_up_serialized_and_send_key_not_blocked(self):
        lock = threading.Lock()
        active = [0, 0]
        started = threading.Event()
        release = threading.Event()
        up_calls = []

        def slow_sh(*a, **k):
            if "up" in a:
                with lock:
                    active[0] += 1
                    active[1] = max(active[1], active[0])
                up_calls.append(a)
                started.set()
                release.wait(2)
                with lock:
                    active[0] -= 1
            return "ok"

        self.ui.sh = slow_sh
        self.ui.send_raw = lambda n, text: "sent"
        self.ui.tmux = lambda *a: types.SimpleNamespace(returncode=0, stdout="")
        results = []

        def one():
            results.append(self.ui.action({"act": "up", "name": "w"}))

        t1 = threading.Thread(target=one)
        t1.start()
        self.assertTrue(started.wait(1))
        # 发消息和按键不受项目动作锁影响
        t0 = time.perf_counter()
        self.assertEqual(self.ui.action({"act": "send", "name": "w", "text": "hi"}), "sent")
        self.assertEqual(self.ui.action({"act": "key", "name": "w", "key": "enter"}), "已按回车")
        self.assertLess((time.perf_counter() - t0) * 1000, 100.0)
        t2 = threading.Thread(target=one)
        t2.start()
        time.sleep(0.1)
        self.assertEqual(len(up_calls), 1, "同一个项目同时进了两次 hub up")
        release.set()
        t1.join(2)
        t2.join(2)
        self.assertEqual(active[1], 1, "同一个项目的 up 没有排队")
        self.assertEqual(len(results), 2)


class MultiProjectActionLockTest(unittest.TestCase):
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
        (self.root / "backup").mkdir(exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "config.json").write_text(json.dumps({
            "tmp_dir": str(self.root / "tmp"), "backup_dir": str(self.root / "backup"),
            "watchdog": False, "notify": False, "quota_auto_resume": False}))
        projects = {}
        for pname in ("p1", "p2"):
            home = self.root / "projects" / pname
            for sub in ("state", "inbox", "log"):
                (home / sub).mkdir(parents=True, exist_ok=True)
            (home / "agents.json").write_text(json.dumps(
                {"boss": "boss", "agents": {"boss": {"kind": "claude", "model": "x"}}}))
            (home / "tasks.json").write_text(json.dumps({"items": []}))
            projects[pname] = {"name": pname, "title": pname, "dir": str(home),
                               "session": f"hub-{pname}", "status": "active"}
        (self.root / "projects.json").write_text(json.dumps({"projects": projects}))
        load_env = dict(env, HUB_HOME=str(self.root / "projects" / "p1"),
                        AGENTHUB_ROOT=str(self.root))
        self.ui = util.load_module(util.ROOT / "ui.py", load_env)
        self.ui.MULTI = True
        self.ui.PROJECT = "p1"
        self.ui.HOME = self.root / "projects" / "p1"
        self.ui.SESSION = "hub-p1"
        self.ui.known_agent = lambda n: True
        self.ui.agent_exited = lambda n: False  # 假会话没有真进程，当作在跑

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def test_different_projects_do_not_wait_for_each_other(self):
        active = [0, 0]
        lock = threading.Lock()
        barrier = threading.Barrier(2)

        def slow_sh(*a, **k):
            with lock:
                active[0] += 1
                active[1] = max(active[1], active[0])
            time.sleep(1)
            with lock:
                active[0] -= 1
            return "ok"

        self.ui.sh = slow_sh

        def one(pname):
            with self.ui.use_project(pname):
                barrier.wait()
                self.ui.action({"act": "up", "name": "boss"})

        ts = [threading.Thread(target=one, args=(p,)) for p in ("p1", "p2")]
        t0 = time.perf_counter()
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(active[1], 2, "不同项目被同一把项目锁串行了")
        self.assertLess(time.perf_counter() - t0, 1.9)  # 排队做至少 2 秒；机器忙时多留余量


class StateVisibleScreenTest(SingleBase):
    def test_state_uses_screen_zero_not_history_tail(self):
        full = (HERE / "sample_ask_claude_hist_full.txt").read_text()
        vis = (HERE / "sample_ask_claude_hist_vis.txt").read_text()
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "provider": "claude", "model": "x"}}}))
        (self.tmp / "tasks.json").write_text(json.dumps({"items": []}))
        self.ui.pane_pids = lambda: {"w": 123}
        self.ui.cli_running = lambda *a, **k: True
        self.ui.screen = lambda name, history=0, fresh=False: vis if history == 0 else full
        seen = {}

        def fake_status(name, alive, running, kind, family=None, context=None, usage=None, capture=None):
            seen["vis"] = capture(0)
            seen["hist"] = capture(500)
            return "ask", "等你确认"

        self.ui.status = fake_status
        self.ui.hubmodel.detect = lambda *a, **k: ""
        self.ui.hubvendor.parse_codex_footer = lambda *a, **k: []
        d = self.ui.state()
        a = d["agents"][0]
        self.assertEqual(seen["vis"], vis, "状态识别拿到的不是可见屏幕 screen(n,0)")
        self.assertEqual(seen["hist"], full)
        self.assertEqual(a["ask_text"], self.ui.hubstate.dialog_text(vis))
        self.assertEqual(a["ask_sig"], self.ui.hubstate.dialog_id(self.ui.hubstate.dialog_text(vis)))
        self.assertNotEqual(a["ask_sig"], self.ui.hubstate.dialog_id(
            self.ui.hubstate.dialog_text("\n".join(full.splitlines()[-40:]))))


class SidebarCacheVersionTest(SingleBase):
    def test_invalidate_and_send_key_do_not_wait_for_sidebar_scan(self):
        started = threading.Event()
        release = threading.Event()
        fresh_calls = [0]

        def slow_fresh():
            fresh_calls[0] += 1
            started.set()
            release.wait(2)
            return {"multi": False, "project": None, "deliverd": True, "hq": None,
                    "projects": [], "archived": [], "chief": {},
                    "chief_hint": {"show": False, "dismissed": False}, "user_unread": 0}

        self.ui._sidebar_payload_fresh = slow_fresh
        self.ui.send_raw = lambda n, text: "sent"
        self.ui.tmux = lambda *a: types.SimpleNamespace(returncode=0, stdout="")
        scan = threading.Thread(target=lambda: self.ui.sidebar_payload(use_cache=True))
        scan.start()
        self.assertTrue(started.wait(1))

        inv_done = threading.Event()

        def inv():
            self.ui.invalidate_sidebar_cache()
            inv_done.set()

        it = threading.Thread(target=inv)
        it.start()
        time.sleep(0.1)
        self.assertTrue(inv_done.is_set(), "invalidate_sidebar_cache 等侧栏扫描")
        it.join(1)

        for d in ({"act": "send", "name": "w", "text": "hi"},
                  {"act": "key", "name": "w", "key": "enter"}):
            done = threading.Event()

            def run(d=d, done=done):
                self.ui.action(d)
                done.set()

            th = threading.Thread(target=run)
            th.start()
            th.join(0.1)
            self.assertTrue(done.is_set(), f"侧栏扫描时动作 {d['act']} 被卡住")
            if not done.is_set():
                release.set()
                th.join(2)

        release.set()
        scan.join(2)
        # 扫描期间作废过，扫完不能把旧结果写回缓存
        self.ui.sidebar_payload(use_cache=True)
        self.assertEqual(fresh_calls[0], 2, "作废期间完成的旧扫描被写进了缓存")

    def test_action_fast_while_pending_scan_blocked(self):
        started = threading.Event()
        release = threading.Event()

        def slow_pending():
            started.set()
            release.wait(2)
            return []

        self.ui.pending_items = slow_pending
        self.ui.send_raw = lambda n, text: "sent"
        self.ui.tmux = lambda *a: types.SimpleNamespace(returncode=0, stdout="")
        scan = threading.Thread(target=lambda: self.ui.sidebar_payload(use_cache=True))
        scan.start()
        self.assertTrue(started.wait(1))
        for d in ({"act": "send", "name": "w", "text": "hi"},
                  {"act": "key", "name": "w", "key": "enter"}):
            done = threading.Event()
            threading.Thread(target=lambda d=d, done=done: (self.ui.action(d), done.set())).start()
            self.assertTrue(done.wait(0.1), f"pending 扫描时动作 {d['act']} 被卡住")
        inv = threading.Event()
        threading.Thread(target=lambda: (self.ui.invalidate_sidebar_cache(), inv.set())).start()
        self.assertTrue(inv.wait(0.1), "pending 扫描时作废侧栏缓存被卡住")
        release.set()
        scan.join(2)


class DirectParamTest(SingleBase):
    def test_no_inspect_signature_compat_helpers(self):
        src = (util.ROOT / "ui.py").read_text()
        self.assertNotIn("inspect.signature", src)
        self.assertNotIn("def _call_status", src)
        self.assertNotIn("def _screen_fresh", src)


class ModuleCacheLockTest(SingleBase):
    def test_module_cache_locks_exist_and_concurrent_access_is_safe(self):
        u = self.ui.hubusage
        c = self.ui.hubconfig
        self.assertTrue(hasattr(u, "_CACHE_LOCK"))
        self.assertTrue(hasattr(c, "_CACHE_LOCK"))
        errors = []
        stop = threading.Event()

        def balance():
            def fake_get(url, headers):
                return {"included": {"balance_usd": 1.0}}
            while not stop.is_set():
                try:
                    u.query_balance("ollama", "", http_get=fake_get)
                    u.clear_balance_cache()
                    u.agy_cached(self.tmp)
                except Exception as e:
                    errors.append(e)
                    return

        def agy():
            while not stop.is_set():
                try:
                    u.agy_usage(run=lambda *a, **k: types.SimpleNamespace(
                        returncode=0, stdout='{"data":{"groups":[{"name":"G","buckets":[{"window":"5h","remaining_fraction":0.5}]}]}}'),
                        cwd=str(self.tmp))
                except Exception as e:
                    errors.append(e)
                    return

        def cfg():
            while not stop.is_set():
                try:
                    c.writable_dir(self.tmp)
                    c.tmp_dir()
                    c.panel_warning()
                    c._cache_clear()
                except Exception as e:
                    errors.append(e)
                    return

        ts = [threading.Thread(target=f) for f in (balance, agy, cfg, cfg)]
        for t in ts:
            t.start()
        time.sleep(0.25)
        stop.set()
        for t in ts:
            t.join(2)
        self.assertEqual(errors, [])



class ArchiveLockTest(SingleBase):
    def test_archive_waits_for_a_running_action_of_that_project(self):
        order, started, go = [], threading.Event(), threading.Event()

        def sh(*a, **k):
            order.append(a[1:4])
            return "ok"
        self.ui.sh = sh

        def hold():
            with self.ui._project_action_locked("alpha"):
                started.set()
                go.wait(3)
                order.append("启动完成")
        t = threading.Thread(target=hold)
        t.start()
        started.wait(2)
        t2 = threading.Thread(target=lambda: self.ui.action({"act": "project_archive", "name": "alpha"}))
        t2.start()
        time.sleep(0.2)
        self.assertEqual(order, [])
        go.set()
        t.join(3)
        t2.join(3)
        self.assertEqual(order, ["启动完成", ("project", "archive", "alpha")])

    def test_pending_cache_is_dropped_after_the_action_too(self):
        calls = []
        self.ui.invalidate_pending_cache = lambda: calls.append("清")
        self.ui._action_unlocked = lambda d: calls.append("动作") or "ok"
        self.ui.action({"act": "approve", "name": "w"})
        self.assertEqual(calls, ["动作", "清"])


class WindowListTest(SingleBase):
    def test_batch_list_does_not_rely_on_tabs(self):
        fmt = []
        out = "101 hub-main:w\n102 hub-main:a.b\n103 其他:x\n坏行\n"
        self.ui.tmux = lambda *a, **k: fmt.append(a) or subprocess.CompletedProcess(a, 0, out, "")
        self.ui._begin_request_cache()
        self.ui._session = lambda: "hub-main"
        self.assertEqual(self.ui.pane_pids(), {"w": 101, "a.b": 102})
        self.assertNotIn("\t", " ".join(fmt[0]))


if __name__ == "__main__":
    unittest.main()
