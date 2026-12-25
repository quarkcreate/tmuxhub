"""1.1.17 后端修复回归。"""
import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class QuotaPathValidationTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.q = util.load_module(util.ROOT / "hubquota.py")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def test_hubquota_paths_reject_bad_names(self):
        for bad in ("../escaped", "..", ".", "", "a/b", "a\\b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.q.set_auto_resume(self.state, bad, False)
                with self.assertRaises(ValueError):
                    self.q._quota_path(self.state, bad)
                with self.assertRaises(ValueError):
                    self.q._prefs_path(self.state, bad)
        self.assertFalse(any(p.name.startswith("escaped") for p in self.tmp.rglob("*")))

    def test_ui_action_rejects_bad_agent_name_for_all_agent_acts(self):
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(self.tmp)}}}))
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        calls = []
        ui.sh = lambda *a, **k: calls.append(a) or ""
        for act in ("quota-auto-resume", "boss", "stop", "role", "ignore_switch",
                    "model_switch", "up", "send", "key", "approve", "deny"):
            with self.subTest(act=act):
                d = {"act": act, "name": "../escaped", "enabled": False, "text": "x", "key": "enter"}
                msg = ui.action(d)
                self.assertIn("没有会话", msg)
        self.assertEqual(calls, [])
        self.assertFalse(any(p.name.startswith("escaped") for p in self.tmp.rglob("*")))
        msg = ui.action({"act": "quota-auto-resume", "name": "w", "enabled": False})
        self.assertIn("已关闭", msg)
        self.assertTrue((self.tmp / "state" / "w.prefs.json").exists())


class QuotaConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.state = self.tmp / "state"
        self.q = util.load_module(util.ROOT / "hubquota.py")
        self.text = ("⚠ Individual quota reached. Please upgrade your subscription to increase your\n"
                     "limits. Resets in 2h0m0s.\nError ID: 61ed9741-954")
        self.t0 = 1_000_000.0

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def test_multithread_quota_status_no_tmp_race_or_field_loss(self):
        errors = []
        barrier = threading.Barrier(8)

        def worker():
            try:
                barrier.wait(5)
                for i in range(40):
                    r = self.q.quota_status("agy", self.text, self.state, "w1",
                                            now=self.t0, family="gemini", context="agy:m")
                    if not r.get("quota"):
                        errors.append(("unexpected", r))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        ts = [threading.Thread(target=worker) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(20)
        self.assertEqual(errors, [])
        d = json.loads((self.state / "w1.quota.json").read_text())
        self.assertEqual(d["family"], "gemini")
        self.assertEqual(d["context"], "agy:m")
        self.assertEqual(d["reset_at"], self.t0 + 7200)
        self.assertFalse(list(self.state.glob("*.tmp")))

    def test_unchanged_quota_fields_do_not_rewrite_and_attempt_preserved(self):
        self.q.quota_status("agy", self.text, self.state, "w1", now=self.t0,
                            family="gemini", context="agy:m")
        self.q.mark_quota_attempt(self.state, "w1", now=self.t0 + 5)
        calls = []
        orig = self.q._quota_save

        def spy(*a, **k):
            calls.append(1)
            return orig(*a, **k)

        self.q._quota_save = spy
        try:
            self.q.quota_status("agy", self.text, self.state, "w1", now=self.t0 + 10,
                                family="gemini", context="agy:m")
        finally:
            self.q._quota_save = orig
        self.assertEqual(calls, [])
        d = json.loads((self.state / "w1.quota.json").read_text())
        self.assertEqual(d.get("attempted_at"), self.t0 + 5)


class DeliveryAuditTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env = dict(env, HUB_DELIVERD_AUTO="0")
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        run(self.h, "add", "a", "claude", "--cwd", str(self.tmp))
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h._capture = lambda n, history=0: ""
        self.h.deliver_pass_for = None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def _result(self, rc=0, out="", err=""):
        return type("R", (), {"returncode": rc, "stdout": out, "stderr": err})()

    def test_tmux_load_or_paste_failure_does_not_enter_or_mark_sent(self):
        for step in ("load-buffer", "paste-buffer"):
            with self.subTest(step=step):
                self.h.inbox_write("a", [])
                e = self.h.inbox_append("a", "x", f"hello-{step}")
                calls = []

                def fake_tmux(*a, **k):
                    calls.append(a)
                    if a and a[0] == step:
                        return self._result(1, err="boom")
                    return self._result(0)

                self.h.tmux = fake_tmux
                res = self.h.deliver_pass(confirm_sec=0)
                self.assertFalse(any(a[0] == "send-keys" for a in calls), calls)
                ent = next(x for x in self.h.inbox_read("a") if x["id"] == e["id"])
                self.assertEqual(ent["status"], "queued")
                self.assertEqual(ent.get("tries", 0), 0)
                self.assertIsNone(ent.get("sent_ts"))
                self.assertIn(step, ent.get("last_error", ""))
                self.assertTrue(any(r[0] == e["id"] and r[1] == "paste_failed" for r in res), res)

    def test_cancel_after_sending_reservation_rejected_and_message_delivered(self):
        e = self.h.inbox_append("a", "x", "reserved")
        state, pasted = {}, []

        def fake_paste(to, entry):
            ent = next(x for x in self.h.inbox_read("a") if x["id"] == entry["id"])
            state["during"] = (ent.get("status"), ent.get("sending_since"), ent.get("sending_ts"))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.h.CMDS["inbox"](["a", "cancel", entry["id"][:6]])
            state["cancel"] = buf.getvalue()
            pasted.append(entry["id"])
            return True

        self.h._paste = fake_paste
        res = self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(state["during"][0], "sending")
        self.assertTrue(state["during"][1] or state["during"][2])
        self.assertIn("已在投递中，无法取消", state["cancel"])
        self.assertEqual(pasted, [e["id"]])
        self.assertTrue(any(r[0] == e["id"] and r[1] == "sent" for r in res), res)
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "queued")
        self.h._capture = lambda n, history=0: "#" + e["id"][:6]
        self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "delivered")
        self.assertTrue(ent.get("read"))

    def test_paste_exception_reverts_sending_to_queued(self):
        e = self.h.inbox_append("a", "x", "timeout")

        def timeout_paste(*a, **k):
            raise TimeoutError("tmux timeout")

        self.h._paste = timeout_paste
        res = self.h.deliver_pass(confirm_sec=0)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent.get("tries", 0), 0)
        self.assertNotIn("sent_ts", ent)
        self.assertIn("TimeoutError", ent.get("last_error", ""))
        self.assertTrue(any(r[0] == e["id"] and r[1] == "paste_failed" for r in res), res)

    def test_stale_sending_is_retried_while_fresh_sending_is_not(self):
        e = self.h.inbox_append("a", "x", "stale")
        es = self.h.inbox_read("a")
        es[0].update(status="sending", sending_since=time.time() - 200,
                     sending_ts=time.time() - 200)
        self.h.inbox_write("a", es)
        pasted = []
        self.h._paste = lambda to, entry: pasted.append(entry["id"]) or True
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(pasted, [e["id"]])
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent.get("tries"), 1)
        # fresh sending 视为仍在投递，不可重投
        self.h.inbox_write("a", [])
        e2 = self.h.inbox_append("a", "x", "fresh")
        es = self.h.inbox_read("a")
        es[0].update(status="sending", sending_since=time.time(), sending_ts=time.time())
        self.h.inbox_write("a", es)
        pasted.clear()
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(pasted, [])
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "sending")

    def test_sending_counts_as_unfinished_in_inbox_and_ui(self):
        e = self.h.inbox_append("a", "x", "busy-send")
        es = self.h.inbox_read("a")
        es[0]["status"] = "sending"
        self.h.inbox_write("a", es)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.h.CMDS["inbox"](["a"])
        self.assertIn("1 条排队中", buf.getvalue())
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.assertEqual(ui.queued_count("a"), 1)

    def test_enter_success_crash_recovers_as_sent_and_does_not_repaste(self):
        e = self.h.inbox_append("a", "x", "enter-crash")
        self.h.tmux = lambda *a, **k: self._result(0)
        orig_finish = self.h._inbox_finish_sending

        def crash_finish(*a, **k):
            raise RuntimeError("crash before finish")

        self.h._inbox_finish_sending = crash_finish
        try:
            with self.assertRaises(RuntimeError):
                self.h.deliver_pass(confirm_sec=30)
        finally:
            self.h._inbox_finish_sending = orig_finish
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "sending")
        self.assertTrue(ent.get("sent_ts"))
        self.assertEqual(ent.get("tries"), 1)
        saved_sent_ts = ent["sent_ts"]
        # 模拟超过 120s 的超时恢复；有 sent_ts 应按“已发送待确认”处理
        es = self.h.inbox_read("a")
        es[0]["sending_since"] = es[0]["sending_ts"] = time.time() - 200
        self.h.inbox_write("a", es)
        pasted = []
        self.h._paste = lambda to, entry: pasted.append(entry["id"]) or True
        self.h.deliver_pass(confirm_sec=30)
        self.assertEqual(pasted, [])
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent["sent_ts"], saved_sent_ts)
        self.assertTrue(ent.get("sending_recovered_at"))
        # 确认窗口内 wait；超时后才允许按现有机制重试
        self.assertEqual(self.h.decide(ent, "idle", ent["sending_recovered_at"] + 1,
                                       False, 30), "wait")
        self.assertEqual(self.h.decide(ent, "idle", ent["sending_recovered_at"] + 31,
                                       False, 30), "send")
        # 屏幕上看到消息短码 => 直接确认送达，仍不重粘
        self.h._capture = lambda n, history=0: "#" + e["id"][:6]
        self.h.deliver_pass(confirm_sec=30)
        self.assertEqual(pasted, [])
        self.assertEqual(self.h.inbox_read("a")[0]["status"], "delivered")

    def test_crash_before_paste_recovers_and_redelivers(self):
        e = self.h.inbox_append("a", "x", "pre-paste-crash")
        es = self.h.inbox_read("a")
        es[0].update(status="sending", sending_since=time.time() - 200,
                     sending_ts=time.time() - 200)
        self.h.inbox_write("a", es)
        pasted = []
        self.h._paste = lambda to, entry: pasted.append(entry["id"]) or True
        self.h.deliver_pass(confirm_sec=30)
        self.assertEqual(pasted, [e["id"]])
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent.get("tries"), 1)
        self.assertTrue(ent.get("sent_ts"))

    def test_cancel_before_paste_is_not_sent_or_resurrected(self):
        e = self.h.inbox_append("a", "x", "cancel-me")
        entered, release = threading.Event(), threading.Event()
        n = {"calls": 0}

        def detect(*a, **k):
            n["calls"] += 1
            if n["calls"] == 2:
                entered.set()
                release.wait(5)
            return ("idle", "", "")

        self.h.detect_status = detect
        pasted = []
        self.h._paste = lambda *a, **k: pasted.append(a) or True
        results = []
        th = threading.Thread(target=lambda: results.extend(self.h.deliver_pass(confirm_sec=0)))
        th.start()
        self.assertTrue(entered.wait(5))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.h.CMDS["inbox"](["a", "cancel", e["id"][:6]])
        release.set()
        th.join(5)
        self.assertFalse(pasted, pasted)
        ent = self.h.inbox_read("a")[0]
        self.assertEqual(ent["status"], "cancelled")

    def test_merge_does_not_overwrite_cancelled_while_other_message_is_sent(self):
        e1 = self.h.inbox_append("a", "x", "first")
        e2 = self.h.inbox_append("a", "x", "second")
        entered, release = threading.Event(), threading.Event()
        pasted = []

        def fake_paste(to, entry):
            pasted.append(entry["id"])
            entered.set()
            release.wait(5)
            return True

        self.h._paste = fake_paste
        th = threading.Thread(target=lambda: self.h.deliver_pass(confirm_sec=0))
        th.start()
        self.assertTrue(entered.wait(5))
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.CMDS["inbox"](["a", "cancel", e2["id"][:6]])
        release.set()
        th.join(5)
        by = {x["id"]: x for x in self.h.inbox_read("a")}
        self.assertEqual(by[e1["id"]]["status"], "queued")
        self.assertEqual(by[e1["id"]].get("tries"), 1)
        self.assertEqual(by[e2["id"]]["status"], "cancelled")
        self.assertEqual(pasted, [e1["id"]])

    def test_reconcile_race_with_deliver_log_produces_single_inbox_entry(self):
        self.h.deliver_pass = lambda *a, **k: []
        orig_log = self.h.log
        logged, release = threading.Event(), threading.Event()

        def slow_log(line):
            orig_log(line)
            logged.set()
            release.wait(5)

        self.h.log = slow_log
        th = threading.Thread(target=lambda: self.h.deliver("a", "race-msg"))
        th.start()
        self.assertTrue(logged.wait(5))
        recovered = self.h.reconcile_current()
        release.set()
        th.join(5)
        self.assertEqual(recovered, 0)
        self.assertEqual(len(self.h.inbox_read("a")), 1)


class ResumeFailureTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.root, env = util.isolated_root()
        env = dict(env, HUB_QUOTA_RESUME="1", HUB_NOTIFY="0", HUB_DELIVERD_AUTO="0",
                   HUB_AGENT="worker")
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.now = time.time()
        self.h.save(self.h.AGENTS, {"boss": "worker", "agents": {
            "worker": {"kind": "agy", "model": "gemini-pro", "cwd": str(self.root)}}})
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now - 60))
        self.h.save(self.h.TASKS, {"next": 2, "items": [
            {"id": 1, "title": "T", "owner": "worker", "status": "进行中",
             "created": stamp, "notes": []}]})
        self.h.pane_pids = lambda: {"worker": 123}
        self.h.cli_running = lambda n, p=None: True
        self.h._capture = lambda n, history=0: ""
        self.h.notify_now = lambda *a, **k: None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def test_failed_deliver_does_not_mark_resumed_and_retries(self):
        old = self.now - 7200
        text = "⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 1h0m0s."
        self.h.hubquota.quota_status("agy", text, self.h.HOME / "state", "worker", now=old,
                                     family="gemini", context="agy:gemini-pro")
        tried = []

        def boom(*a, **k):
            tried.append(a)
            raise RuntimeError("disk full")

        self.h.deliver = boom
        acts = self.h.resume_tick(now=self.now)
        qi = self.h.hubquota.quota_info(self.h.HOME / "state", "worker")
        self.assertTrue(acts and acts[-1][2] != "sent", acts)
        self.assertIsNone(qi.get("resumed_at"))
        self.assertTrue(qi.get("resume_failed"), qi)
        self.assertEqual(qi["resume_failed"].get("attempts"), 1)
        self.assertEqual(len(tried), 1)

        self.h.deliver = lambda *a, **k: {"id": "ok"}
        acts2 = self.h.resume_tick(now=self.now + 2)
        qi2 = self.h.hubquota.quota_info(self.h.HOME / "state", "worker")
        self.assertIn(("worker", 1, "sent"), acts2)
        self.assertIsNotNone(qi2.get("resumed_at"))
        self.assertIsNone(qi2.get("resume_failed"))


class BusyStateAndLoginTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hubstate.py")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_ollama_login_screen_recognized(self):
        screen = "Invalid API key · Please run /login\n────\n❯ \n────"
        self.assertTrue(self.h.needs_login(screen, "ollama"))
        self.assertEqual(self.h.detect("x", "ollama", True, True,
                                       lambda h: screen, lambda *a: False, self.tmp)[0],
                         "needs_login")

    def test_busy_with_draft_input_and_new_spinner_forms(self):
        draft = ("✻ Thinking… (3s · esc to interrupt)\n────\n"
                 "❯ 把 ollama-GLM 的会话重启一下\n────\n"
                 "  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt")
        self.assertTrue(self.h.has_busy_status(draft))
        rows = (
            "· Gesticulating… (22m 14s · ↓ 77.1k tokens)",
            "· Newspapering… (7m 47s · ↓ 47.6k tokens · thinking)",
            "✻ Thinking… (1m 5s · esc to interrupt)",
        )
        for row in rows:
            self.assertTrue(self.h.has_busy_status(row), row)
        self.assertFalse(self.h.has_busy_status("  • Working (3s • esc to interrupt)"))


class HubConfigCacheTest(unittest.TestCase):
    def test_writable_probe_cached_across_tmp_dir_and_panel_warning(self):
        self.saved = dict(os.environ)
        root, env = util.isolated_root()
        env = dict(env, HUB_BACKUP_DIR=str(root / "backup"), HUB_TMP_DIR=str(root / "tmp"))
        for k, v in env.items():
            os.environ[k] = str(v)
        (root / "tmp").mkdir()
        try:
            hc = util.load_module(util.ROOT / "hubconfig.py")
            hc.save(hc.load())
            calls = []
            orig = hc.tempfile.NamedTemporaryFile

            def fake(*a, **k):
                calls.append(1)
                return orig(*a, **k)

            hc.tempfile.NamedTemporaryFile = fake
            try:
                first = hc.tmp_dir()
                for _ in range(5):
                    self.assertEqual(hc.tmp_dir(), first)
                    hc.panel_warning()
                self.assertEqual(len(calls), 1)
                other = root / "tmp2"
                other.mkdir()
                cfg = hc.load()
                cfg["tmp_dir"] = str(other)
                hc.save(cfg)
                self.assertEqual(hc.tmp_dir(), str(other))
                self.assertEqual(len(calls), 2)
            finally:
                hc.tempfile.NamedTemporaryFile = orig
        finally:
            os.environ.clear()
            os.environ.update(self.saved)
            util.safe_rmtree(root)


class QuotaRecoveryEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.state = self.tmp / "state"
        self.state.mkdir()
        self.q = util.load_module(util.ROOT / "hubquota.py")
        self.t0 = 1_000_000.0
        self.agy_text = ("⚠ Individual quota reached. Please upgrade your subscription to increase your\n"
                         "limits. Resets in 2h0m0s.\nError ID: 61ed9741-954\n────\n>\n────\n"
                         "? for shortcuts      auto · Gemini · medium")
        self.claude_text = ("  ⎿  You've hit your weekly limit · resets Dec 17 at 12pm (America/Los_Angeles)\n"
                            "     /upgrade or /usage-credits to finish\n❯ \n  Ollama $60/$60 | 7d 1req")
        self.codex_text = ("You've hit your usage limit. Upgrade to Plus or wait.\n"
                           "❯ \n  5h limit: 40% left · resets at 10:30 PM")
        self.ollama_text = ("You've hit your weekly limit · resets Dec 17 at 12pm\n"
                            "❯ \n  Ollama $16.04/$300 (5%, resets 01/19) | 7d 1req")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_agy_usage_cache_later_with_balance_recovers(self):
        r0 = self.q.quota_status("agy", self.agy_text, self.state, "g", now=self.t0,
                                 family="gemini", context="agy:gemini-pro")
        self.assertTrue(r0["quota"])
        usage = {"available": True, "updated_ts": self.t0 + 100,
                 "buckets": [{"group": "Gemini", "window": "5h", "remaining": 40},
                             {"group": "Claude", "window": "5h", "remaining": 0}]}
        r1 = self.q.quota_status("agy", self.agy_text, self.state, "g", now=self.t0 + 101,
                                 family="gemini", context="agy:gemini-pro", usage=usage)
        self.assertFalse(r1["quota"])
        self.assertTrue(r1.get("maybe_recovered"))
        qi = self.q.quota_info(self.state, "g", family="gemini", context="agy:gemini-pro")
        self.assertTrue(qi.get("maybe_recovered"))
        self.assertEqual(qi["usage_recovered"]["source"], "/usage")
        old_usage = dict(usage, updated_ts=self.t0 - 1)
        r2 = self.q.quota_status("agy", self.agy_text, self.state, "g2", now=self.t0,
                                 family="gemini", usage=None)
        self.assertTrue(r2["quota"])
        self.q.quota_status("agy", self.agy_text, self.state, "g3", now=self.t0,
                            family="gemini", usage=old_usage)
        r3 = self.q.quota_status("agy", self.agy_text, self.state, "g3", now=self.t0 + 1,
                                 family="gemini", usage=old_usage)
        self.assertTrue(r3["quota"])
        self.assertFalse(self.q.quota_info(self.state, "g3").get("maybe_recovered"))

    def test_codex_footer_after_error_with_left_recovers(self):
        r0 = self.q.quota_status("codex", "You've hit your usage limit. Upgrade to Plus.",
                                 self.state, "c", now=self.t0)
        self.assertTrue(r0["quota"])
        r1 = self.q.quota_status("codex", self.codex_text, self.state, "c", now=self.t0 + 1)
        self.assertFalse(r1["quota"])
        self.assertTrue(r1.get("maybe_recovered"))
        self.assertTrue(self.q.quota_info(self.state, "c").get("maybe_recovered"))
        bad_order = "5h limit: 40% left\nYou've hit your usage limit. Upgrade to Plus."
        self.q.quota_status("codex", "You've hit your usage limit.", self.state, "c2", now=self.t0)
        r2 = self.q.quota_status("codex", bad_order, self.state, "c2", now=self.t0 + 1)
        self.assertTrue(r2["quota"])

    def test_claude_statusline_later_and_under_100_recovers(self):
        self.q.quota_status("claude", self.claude_text, self.state, "p", now=self.t0)
        (self.state / "p.status.json").write_text(json.dumps({
            "_updated_ts": self.t0 + 10,
            "rate_limits": {"five_hour": {"used_percentage": 20},
                            "seven_day": {"used_percentage": 30}}}))
        r1 = self.q.quota_status("claude", self.claude_text, self.state, "p", now=self.t0 + 11)
        self.assertFalse(r1["quota"])
        self.assertTrue(r1.get("maybe_recovered"))
        self.assertEqual(r1["usage_recovered"]["source"], "statusLine")
        # 旧时间戳不恢复
        self.q.quota_status("claude", self.claude_text, self.state, "old", now=self.t0)
        (self.state / "old.status.json").write_text(json.dumps({
            "_updated_ts": self.t0 - 1,
            "rate_limits": {"five_hour": {"used_percentage": 1}}}))
        r2 = self.q.quota_status("claude", self.claude_text, self.state, "old", now=self.t0 + 1)
        self.assertTrue(r2["quota"])
        # 使用率 100% 不恢复
        self.q.quota_status("claude", self.claude_text, self.state, "full", now=self.t0)
        (self.state / "full.status.json").write_text(json.dumps({
            "_updated_ts": self.t0 + 10,
            "rate_limits": {"five_hour": {"used_percentage": 100},
                            "seven_day": {"used_percentage": 30}}}))
        r3 = self.q.quota_status("claude", self.claude_text, self.state, "full", now=self.t0 + 11)
        self.assertTrue(r3["quota"])

    def test_codex_real_error_curly_quote_and_retry_time(self):
        text = "■ You’ve hit your usage limit. Upgrade to Pro … or try again at 3:34 AM."
        self.assertTrue(self.q.quota("codex", text))
        self.assertTrue(self.q.quota("codex", "• You've hit your usage limit. Upgrade to Pro."))
        self.assertFalse(self.q.quota("codex", "❯ 正常对话\n输出里提到 usage limit 不算"))
        self.assertFalse(self.q.quota("codex", "■ 普通进度提示\n  5h limit: 40% left"))
        local = lambda y, m, d, hh, mm: time.mktime((y, m, d, hh, mm, 0, 0, 0, -1))
        r = self.q.quota_status("codex", text, self.state, "c1", now=local(2026, 12, 19, 1, 0))
        self.assertTrue(r["quota"])
        self.assertAlmostEqual(r["reset_at"], local(2026, 12, 19, 3, 34), delta=1)
        r2 = self.q.quota_status("codex", text, self.state, "c2", now=local(2026, 12, 19, 5, 0))
        self.assertTrue(r2["quota"])
        self.assertAlmostEqual(r2["reset_at"], local(2026, 12, 20, 3, 34), delta=1)

    def test_codex_error_with_footer_after_recovers_not_conflict(self):
        text = ("■ You’ve hit your usage limit. Upgrade to Pro … or try again at 3:34 AM.\n"
                "❯ \n  5h limit: 40% left · resets at 10:30 PM")
        now = time.mktime((2026, 12, 19, 1, 0, 0, 0, 0, -1))
        r = self.q.quota_status("codex", text, self.state, "cf", now=now)
        self.assertFalse(r["quota"])
        self.assertTrue(r.get("maybe_recovered"))
        self.assertEqual(r["usage_recovered"]["source"], "底栏")

    def test_ollama_statusline_money_newer_and_under_limit_recovers(self):
        # 无时间戳：按屏幕上出现在报错之后判断
        r0 = self.q.quota_status("ollama", self.ollama_text, self.state, "o", now=self.t0)
        self.assertFalse(r0["quota"])
        self.assertTrue(r0.get("maybe_recovered"))
        self.assertEqual(r0["usage_recovered"]["source"], "statusline")
        # 仍 100% $60/$60 不恢复
        full = self.ollama_text.replace("$16.04/$300", "$60/$60")
        r1 = self.q.quota_status("ollama", full, self.state, "of", now=self.t0)
        self.assertTrue(r1["quota"])
        # 有旧时间戳时不按屏幕位置恢复
        err_only = "You've hit your weekly limit · resets Dec 17 at 12pm"
        self.q.quota_status("ollama", err_only, self.state, "old", now=self.t0)
        (self.state / "old.status.json").write_text(json.dumps({"_updated_ts": self.t0 - 1}))
        r2 = self.q.quota_status("ollama", self.ollama_text, self.state, "old", now=self.t0 + 1)
        self.assertTrue(r2["quota"])
        # 时间戳晚于 first_seen 且金额有余量才恢复
        self.q.quota_status("ollama", err_only, self.state, "new", now=self.t0)
        (self.state / "new.status.json").write_text(json.dumps({"_updated_ts": self.t0 + 10}))
        r3 = self.q.quota_status("ollama", self.ollama_text, self.state, "new", now=self.t0 + 11)
        self.assertFalse(r3["quota"])
        self.assertTrue(r3.get("maybe_recovered"))


class PanelRecoveryLabelTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "agents.json").write_text(json.dumps({"boss": None, "agents": {
            "g": {"kind": "agy", "provider": "agy", "model": "gemini-pro", "cwd": str(self.tmp)}}}))
        self.ui.pane_pids = lambda: {"g": 1}
        self.ui.cli_running = lambda n, p=None: True
        old = ("⚠ Individual quota reached. Please upgrade your subscription to increase your\n"
               "limits. Resets in 2h0m0s.\nError ID: 61ed9741-954\n❯ \n  Ollama $60/$60")
        self.ui.screen = lambda n, h=0, fresh=False: old
        self.ui.hubusage.query_balance = lambda *a, **k: {"available": False, "reason": "x"}
        self.t0 = time.time() - 1000
        self.ui.hubquota.quota_status("agy", old, self.ui.HOME / "state", "g",
                                      now=self.t0, family="gemini", context="agy:gemini-pro")
        key = ("agy", self.ui.hubconfig.tmp_dir())
        self.ui.hubusage.AGY_CACHE[key] = (time.time(), {"available": True,
            "updated_ts": time.time(), "buckets": [
                {"group": "Gemini", "window": "5h", "remaining": 40}]})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def test_state_row_and_sidebar_label_show_usage_recovery(self):
        row = next(a for a in self.ui.state()["agents"] if a["name"] == "g")
        self.assertNotEqual(row["st"], "quota")
        self.assertTrue(row["quota_maybe_recovered"])
        self.assertEqual(row["status_label"], "额度可能已恢复（来自 /usage）")
        side = next(a for a in self.ui._sidebar_project(
            "main", {"title": "M"}, 0, True, with_agents=True)["agents"] if a["name"] == "g")
        self.assertTrue(side.get("quota_maybe_recovered"))
        self.assertEqual(side["status_label"], "额度可能已恢复（来自 /usage）")


if __name__ == "__main__":
    unittest.main()
