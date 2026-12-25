"""1.1.18 可暂停大总管：默认暂停、命令、消息转收、并发、首条提示、界面接口。"""
import contextlib
import copy
import io
import json
import os
import threading
import time
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ChiefBase(unittest.TestCase):
    def setUp(self):
        self.root, self.env = util.isolated_root(HUB_WATCHDOG="0")
        self.saved = dict(os.environ)
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", self.env)
        os.environ.pop("HUB_AGENT", None)  # 终端身份：没有会话身份
        self.h.ensure_hq()
        self._orig_sleep = self.h.time.sleep
        self.h.time.sleep = lambda s: None
        self.tmux_calls = []
        self.h.tmux = lambda *a, **k: (self.tmux_calls.append(a) or
                                       type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda n, p=None: False
        self.real_deliver_pass = self.h.deliver_pass
        self.h.deliver_pass = lambda *a, **k: []
        self.h.ensure_deliverd = lambda: False
        self.h._auto_start_allowed = lambda: False
        self.h.detect_status = lambda n, a, p=None: ("off", "", "")

    def tearDown(self):
        self.h.time.sleep = self._orig_sleep
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def hq_reg(self):
        with self.h.use_project("hq"):
            return self.h.reg()

    def user_items(self):
        with self.h.user_inbox_locked():
            return self.h.user_inbox_load_locked()["items"]

    def hq_inbox(self, boss="boss"):
        with self.h.use_project("hq"):
            return self.h.inbox_read(boss)


class FreshInstallTest(ChiefBase):
    def test_fresh_install_chief_default_paused_and_not_started(self):
        r = self.hq_reg()
        boss = r["agents"]["boss"]
        self.assertTrue(boss.get("stopped"))
        self.assertTrue(boss.get("default_paused"))
        launches = []
        self.h.ensure_session = lambda: None
        self.h.launch = lambda name, a: launches.append(name)
        self.h._sid_in_use = lambda sid: False
        self.h.cmd_up([])
        self.assertEqual(launches, [])
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))
        self.assertIn("暂停", run(self.h, "chief", "status"))
        # 看门狗也不拉起、不提醒
        os.environ["HUB_WATCHDOG"] = "1"
        with self.h.use_project("hq"):
            self.h.watchdog_tick(now=time.time())
        self.assertEqual(launches, [])
        self.assertEqual(self.hq_inbox(), [])
        self.assertEqual(self.user_items(), [])

    def test_upgrade_existing_chief_state_untouched(self):
        root2, env2 = util.isolated_root(HUB_WATCHDOG="0")
        try:
            hqdir = root2 / "projects" / "hq"
            hqdir.mkdir(parents=True)
            (hqdir / "agents.json").write_text(json.dumps({
                "boss": "boss", "agents": {"boss": {"kind": "claude", "provider": "claude"}}}))
            h2 = util.load_module(util.ROOT / "hub", env2)
            h2.ensure_hq()
            with h2.use_project("hq"):
                a = h2.reg()["agents"]["boss"]
            self.assertFalse(a.get("stopped"))
            self.assertFalse(a.get("default_paused"))
            # 原有手动停用（无 default_paused）也保持原样
            (hqdir / "agents.json").write_text(json.dumps({
                "boss": "boss", "agents": {"boss": {"kind": "claude", "provider": "claude",
                                                     "stopped": True}}}))
            h3 = util.load_module(util.ROOT / "hub", env2)
            h3.ensure_hq()
            with h3.use_project("hq"):
                a3 = h3.reg()["agents"]["boss"]
            self.assertTrue(a3.get("stopped"))
            self.assertFalse(a3.get("default_paused"))
        finally:
            util.safe_rmtree(root2)


class ChiefCommandTest(ChiefBase):
    def test_pause_resume_status_and_refuse_inside_session(self):
        self.assertIn("已暂停", run(self.h, "chief", "status"))
        # 恢复只认面板：会话里、终端里都拒绝
        for who in ("worker", None):
            os.environ.pop("HUB_AGENT", None)
            if who:
                os.environ["HUB_AGENT"] = who
            with self.assertRaises(SystemExit) as cm:
                run(self.h, "chief", "resume")
            self.assertIn("只能在面板里", str(cm.exception))
        self.h._PANEL_OK = True
        launches = []
        self.h.ensure_session = lambda: None
        self.h.launch = lambda name, a: launches.append((name, a.get("session_id")))
        self.h._sid_in_use = lambda sid: False
        out = run(self.h, "chief", "resume")
        self.assertIn("已开启", out)
        self.assertEqual([x[0] for x in launches], ["boss"])
        r = self.hq_reg()
        self.assertFalse(r["agents"]["boss"].get("stopped"))
        self.assertFalse(r["agents"]["boss"].get("default_paused"))
        self.assertIn("已开启", run(self.h, "chief", "status"))
        run(self.h, "chief", "pause")
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("paused_by_user"))
        self.assertIn("已暂停", run(self.h, "chief", "status"))

    def test_stop_chief_is_the_same_as_pause_and_open_to_sessions(self):
        os.environ["HUB_AGENT"] = "worker"  # 暂停是踩刹车，会话里也能做
        with self.h.use_project("hq"):
            self.h.inbox_append("boss", "p1/boss", "queued-before-stop")
        out = run(self.h, "stop", "boss")
        self.assertIn("大总管已暂停", out)
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))
        self.assertEqual(self.hq_inbox(), [])
        self.assertEqual([e["text"] for e in self.user_items()], ["queued-before-stop"])

    def test_reconcile_does_not_resurrect_dropped_watchdog_or_transferred(self):
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg(); a = r["agents"]["boss"]
                a.pop("stopped", None); a.pop("default_paused", None)
                self.h.save(self.h.AGENTS, r)
        self.h.deliver("boss", "排队汇报", sender="p1/boss")
        self.h.deliver("boss", "[看门狗] 项目很久没汇报", sender="看门狗")
        self.assertTrue(self.hq_inbox())
        self.h._chief_pause(manual=True)
        self.assertEqual(self.hq_inbox(), [])
        self.assertEqual([e["text"] for e in self.user_items()], ["排队汇报"])
        with self.h.use_project("hq"):
            recovered = self.h.reconcile_current()
        self.assertEqual(recovered, 0)
        self.assertEqual(self.hq_inbox(), [])
        self.assertEqual([e["text"] for e in self.user_items()], ["排队汇报"])

    def test_up_force_chief_refused_outside_the_panel(self):
        launches = []
        self.h.ensure_session = lambda: None
        self.h.launch = lambda name, a: launches.append(name)
        self.h._sid_in_use = lambda sid: False
        os.environ["HUB_AGENT"] = "worker"
        for args in (["boss", "--force"], ["--force"]):
            with self.subTest(args=args):
                with self.assertRaises(SystemExit) as cm:
                    self.h.cmd_up(args)
                self.assertIn("只能在面板里", str(cm.exception))
        os.environ.pop("HUB_AGENT", None)
        self.assertEqual(launches, [])
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))

    def test_restart_with_and_model_switch_do_not_start_paused_chief(self):
        launches = []
        self.h.launch = lambda name, a: launches.append(name)
        a = self.hq_reg()["agents"]["boss"]
        self.h._restart_with("boss", dict(a), automatic=False)
        self.assertEqual(launches, [])
        self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))
        # 暂停时切模型：只保存选择，不重启
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.cmd_model(["boss", "--model", "paused-model"])
        self.assertEqual(launches, [])
        r = self.hq_reg()
        self.assertEqual(r["agents"]["boss"]["model"], "paused-model")
        self.assertTrue(r["agents"]["boss"].get("stopped"))
        # 待切换队列走 apply_pending_switches 也不能启动暂停的大总管
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg(); b = r["agents"]["boss"]
                b["pending_provider"] = "claude"; b["pending_model"] = "pending-m"
                self.h.save(self.h.AGENTS, r)
        self.h.apply_pending_switches()
        self.assertEqual(launches, [])
        r = self.hq_reg()
        self.assertEqual(r["agents"]["boss"]["model"], "pending-m")
        self.assertNotIn("pending_provider", r["agents"]["boss"])

    def test_user_inbox_prunes_read_keeps_all_unread(self):
        items = []
        for i in range(205):
            items.append({"id": f"r{i:03d}", "project": "p1", "from": "p1/boss",
                          "session": "boss", "to": "boss", "ts": f"2026-12-23 08:{i // 60:02d}:{i % 60:02d}",
                          "text": f"read-{i}", "read": True})
        items.append({"id": "u1", "project": "p1", "from": "p1/boss", "session": "boss",
                      "to": "boss", "ts": "2026-12-23 09:00:00", "text": "unread-1", "read": False})
        items.append({"id": "u2", "project": "p1", "from": "p1/boss", "session": "boss",
                      "to": "boss", "ts": "2026-12-23 09:00:01", "text": "unread-2", "read": False})
        with self.h.user_inbox_locked():
            self.h.user_inbox_save_locked({"items": items})
        self.h.deliver("boss", "new-unread", sender="p1/boss")
        ui = self.user_items()
        unread = [e for e in ui if not e.get("read")]
        read = [e for e in ui if e.get("read")]
        self.assertEqual({e["text"] for e in unread}, {"unread-1", "unread-2", "new-unread"})
        self.assertEqual(len(read), 200)
        self.assertIn("r204", {e["id"] for e in read})

    def test_pause_crash_between_user_write_and_hq_delete_is_deduped(self):
        with self.h.use_project("hq"):
            orig_e = self.h.inbox_append("boss", "p1/boss", "断电也不能丢")
        orig_write = self.h.inbox_write

        def crash_after_write(name, entries):
            orig_write(name, entries)
            raise RuntimeError("模拟断电")

        self.h.inbox_write = crash_after_write
        try:
            with self.assertRaises(RuntimeError):
                self.h._chief_pause(manual=True)
        finally:
            self.h.inbox_write = orig_write
        # 新顺序：用户收件箱已写（即便 hq 删除前断电），hq 已删；旧顺序这里会丢
        ui = self.user_items()
        self.assertEqual([e["text"] for e in ui], ["断电也不能丢"])
        self.assertEqual(ui[0]["id"], orig_e["id"])
        self.assertEqual(self.hq_inbox(), [])
        # 重跑暂停不会出现第二条
        self.h._chief_pause(manual=True)
        ui = self.user_items()
        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["text"], "断电也不能丢")
        self.assertEqual(ui[0]["id"], orig_e["id"])
        self.assertEqual(self.hq_inbox(), [])

    def test_pause_transfers_queued_and_drops_watchdog_with_log(self):
        with self.h.use_project("hq"):
            self.h.inbox_append("boss", "p1/boss", "普通汇报", ts="2026-12-23 10:00:00")
            self.h.inbox_append("boss", "看门狗", "[看门狗] 项目很久没汇报", ts="2026-12-23 10:01:00")
            e3 = self.h.inbox_append("boss", "p1/boss", "已送达的旧消息")
            es = self.h.inbox_read("boss")
            es[-1]["status"] = "delivered"
            self.h.inbox_write("boss", es)
        run(self.h, "chief", "pause")
        left = self.hq_inbox()
        self.assertEqual([e["text"] for e in left], ["已送达的旧消息"])
        ui = self.user_items()
        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["text"], "普通汇报")
        self.assertEqual(ui[0]["project"], "p1")
        self.assertEqual(ui[0]["session"], "boss")
        self.assertEqual(ui[0]["ts"], "2026-12-23 10:00:00")
        self.assertFalse(ui[0]["read"])
        logf = self.root / "projects" / "hq" / "log" / "messages.log"
        txt = logf.read_text()
        self.assertIn("看门狗", txt)
        self.assertIn("丢弃", txt)
        self.assertNotIn("项目很久没汇报", "".join(e["text"] for e in ui))


class SendRedirectTest(ChiefBase):
    def test_send_all_hq_chief_aliases_go_to_user_inbox(self):
        with self.h.use_project("hq"):
            r = self.h.reg()
            a = r["agents"].pop("boss")
            r["agents"]["opus"] = a
            r["boss"] = "opus"
            self.h.save(self.h.AGENTS, r)
        os.environ["HUB_AGENT"] = "boss"
        out = run(self.h, "send", "boss", "内部发给总管")
        self.assertIn("大总管已暂停，消息已转给用户", out)
        self.assertIn("hub send hq/boss", out)
        out2 = run(self.h, "send", "opus", "内部叫名字")
        self.assertIn("大总管已暂停，消息已转给用户", out2)
        out3 = run(self.h, "send", "hq/opus", "跨项目叫名字")
        self.assertIn("大总管已暂停，消息已转给用户", out3)
        # hq/boss 也进用户收件箱
        out4 = run(self.h, "send", "hq/boss", "跨项目 boss")
        self.assertIn("大总管已暂停，消息已转给用户", out4)
        ui = self.user_items()
        self.assertEqual(len(ui), 4)
        self.assertTrue(all(e["project"] == "hq" for e in ui))
        self.assertTrue(all(not e["read"] for e in ui))
        self.assertEqual(self.hq_inbox("opus"), [])

    def test_cross_project_source_project_recorded(self):
        run(self.h, "project", "new", "p1")
        with self.h.use_project("p1"):
            self.h._caller_window = lambda: ("p1", "boss")  # 模拟真在 p1 的 boss 窗口里
            out = run(self.h, "send", "hq/boss", "汇报进度")
        self.assertIn("大总管已暂停，消息已转给用户", out)
        ui = self.user_items()
        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["project"], "p1")
        self.assertEqual(ui[0]["session"], "boss")
        self.assertEqual(ui[0]["from"], "p1/boss")
        self.assertEqual(ui[0]["text"], "汇报进度")
        self.assertTrue(ui[0]["id"])
        self.assertEqual(self.hq_inbox(), [])

    def test_resume_no_replay_first_message_notice_once(self):
        with self.h.use_project("hq"):
            self.h.inbox_append("boss", "p1/boss", "暂停时排队")
        run(self.h, "chief", "pause")  # 转给用户 1 条
        os.environ["HUB_AGENT"] = "boss"
        run(self.h, "send", "boss", "暂停时新来")
        self.assertEqual([e["text"] for e in self.user_items()], ["暂停时排队", "暂停时新来"])
        launches = []
        self.h.ensure_session = lambda: None
        self.h.launch = lambda name, a: launches.append(name)
        self.h._sid_in_use = lambda sid: False
        os.environ.pop("HUB_AGENT", None)
        self.h._PANEL_OK = True  # 面板操作
        run(self.h, "chief", "resume")
        self.assertEqual(launches, ["boss"])
        self.assertEqual(self.hq_inbox(), [])  # 不补发
        os.environ["HUB_AGENT"] = "boss"
        run(self.h, "send", "boss", "恢复后第一条")
        inbox = self.hq_inbox()
        self.assertEqual(len(inbox), 2)
        self.assertEqual(inbox[0]["text"], "暂停期间有 2 条消息给了用户，见面板‘给你的消息’")
        self.assertEqual(inbox[1]["text"], "恢复后第一条")
        self.assertNotIn("暂停期间有", inbox[1]["text"])
        self.assertNotIn("暂停时排队", inbox[0]["text"])
        self.assertNotIn("暂停时新来", inbox[0]["text"])
        run(self.h, "send", "boss", "恢复后第二条")
        inbox = self.hq_inbox()
        self.assertEqual(len(inbox), 3)
        self.assertEqual(inbox[2]["text"], "恢复后第二条")
        self.assertNotIn("暂停期间有", inbox[1]["text"] + inbox[2]["text"])
        self.assertEqual(len(self.user_items()), 2)


class ConcurrencyTest(ChiefBase):
    def _reset_running(self):
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg()
                a = r["agents"]["boss"]
                a.pop("stopped", None); a.pop("default_paused", None); a.pop("paused_by_user", None)
                self.h.save(self.h.AGENTS, r)
            with self.h.inbox_locked():
                self.h.inbox_write("boss", [])
        with self.h.user_inbox_locked():
            self.h.user_inbox_save_locked({"items": []})
            self.h._chief_meta_save_locked({"paused_user_count": 0, "resume_notice_count": 0})

    def test_pause_racing_send_always_lands_once_in_user_inbox(self):
        for i in range(8):
            self._reset_running()
            barrier = threading.Barrier(2)
            errs = []

            def do_pause():
                try:
                    barrier.wait(5)
                    self.h._chief_pause(manual=True)
                except Exception as e:
                    errs.append(e)

            def do_send():
                try:
                    barrier.wait(5)
                    self.h.deliver("boss", f"race-{i}", sender="p1/boss")
                except Exception as e:
                    errs.append(e)

            t1 = threading.Thread(target=do_pause)
            t2 = threading.Thread(target=do_send)
            t1.start(); t2.start(); t1.join(10); t2.join(10)
            self.assertFalse(errs, errs)
            ui = [e for e in self.user_items() if e.get("text") == f"race-{i}"]
            self.assertEqual(len(ui), 1, f"iter {i}: {self.user_items()}")
            hq = [e for e in self.hq_inbox() if e.get("text") == f"race-{i}"]
            self.assertEqual(hq, [], f"iter {i}: {self.hq_inbox()}")
            self.assertTrue(self.hq_reg()["agents"]["boss"].get("stopped"))

    def test_pause_waits_for_inflight_sending_then_delivers_or_transfers_once(self):
        for mode in ("queued-transfer", "delivered"):
            with self.subTest(mode=mode):
                self._reset_running()
                with self.h.use_project("hq"):
                    self.h.inbox_append("boss", "p1/boss", "inflight-" + mode)
                self.h.pane_pids = lambda: {"boss": 1}
                self.h.cli_running = lambda n, p=None: True
                self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
                self.h._capture = lambda n, history=0: ""
                self.h.deliver_pass = self.real_deliver_pass
                self.h.time.sleep = self._orig_sleep
                self.h._post_enter_check = (lambda to, e, **kw: "retry_cleared") if mode == "delivered" else (lambda to, e, **kw: "ok")
                entered, release = threading.Event(), threading.Event()
                def fake_paste(to, entry):
                    entered.set()
                    release.wait(5)
                    return True
                self.h._paste = fake_paste
                deliver_errors = []
                def run_deliver():
                    try:
                        self.h.deliver_pass(confirm_sec=0)
                    except Exception as e:
                        deliver_errors.append(e)
                dt = threading.Thread(target=run_deliver)
                dt.start()
                self.assertTrue(entered.wait(5))
                with self.h.use_project("hq"):
                    self.assertEqual(self.h.inbox_read("boss")[0]["status"], "sending")
                pause_errors = []
                def run_pause():
                    try:
                        self.h._chief_pause(manual=True)
                    except Exception as e:
                        pause_errors.append(e)
                pt = threading.Thread(target=run_pause)
                pt.start()
                # 暂停在等待在途投递，且没拿着路由锁：期间新消息还能立刻转给用户
                time.sleep(0.1)
                pause_waited = pt.is_alive()
                t0 = time.time()
                self.h.deliver("boss", "during-wait", sender="p1/boss")
                send_wait = time.time() - t0
                release.set()
                dt.join(10)
                pt.join(10)
                self.assertTrue(pause_waited, "暂停应在等在途 sending")
                self.assertLess(send_wait, 1.0)
                self.assertFalse(deliver_errors, deliver_errors)
                self.assertFalse(pause_errors, pause_errors)
                ui = [e for e in self.user_items() if e.get("text") == "inflight-" + mode]
                with self.h.use_project("hq"):
                    hq = [e for e in self.h.inbox_read("boss")
                          if e.get("text") == "inflight-" + mode]
                if mode == "delivered":
                    self.assertEqual(len(ui), 0)
                    self.assertEqual(len(hq), 1)
                    self.assertEqual(hq[0]["status"], "delivered")
                    self.assertNotEqual(hq[0]["status"], "queued")
                else:
                    self.assertEqual(len(ui), 1)
                    self.assertEqual(len(hq), 0)
                    self.assertFalse(any(e.get("read") for e in ui))
                    self.assertEqual(hq, [])
                # 两者不能同时发生，也不能都没有
                self.assertEqual(len(ui) + len([x for x in hq if x.get("status") in ("delivered", "sending", "queued")]), 1)

    def test_pause_rechecks_inflight_after_inbox_lock_and_retries(self):
        self._reset_running()
        with self.h.use_project("hq"):
            e = self.h.inbox_append("boss", "p1/boss", "race-after-wait")
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.time.sleep = self._orig_sleep
        real_wait = self.h._wait_inflight_markers
        calls = {"n": 0}
        wait_started, allow = threading.Event(), threading.Event()
        retry_waiting = threading.Event()
        def hook(timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                wait_started.set()
                allow.wait(5)
                return True
            retry_waiting.set()
            return real_wait(timeout=timeout)
        self.h._wait_inflight_markers = hook
        errors = []
        def run_pause():
            try:
                self.h._chief_pause(manual=True)
            except Exception as exc:
                errors.append(exc)
        pt = threading.Thread(target=run_pause)
        pt.start()
        self.assertTrue(wait_started.wait(5))
        # 等待刚结束、暂停还没拿收件箱锁时，另一线程旧快照标记并预留成功
        self.assertTrue(self.h._inbox_reserve_sending("boss", e["id"]))
        self.h._mark_inflight("boss", e["id"])
        allow.set()
        self.assertTrue(retry_waiting.wait(5), "拿到收件箱锁后应再查一次在途标记并重试等待")
        self.assertEqual([x for x in self.user_items() if x.get("id") == e["id"]], [])
        with self.h.use_project("hq"):
            self.assertEqual(self.h.inbox_read("boss")[0]["status"], "sending")
            # 让在途投递完成（写结果）后再清标记
            es = self.h.inbox_read("boss")
            es[0].update(status="delivered", delivered_ts="now", read=True)
            self.h.inbox_write("boss", es)
        self.h._clear_inflight("boss", e["id"])
        pt.join(10)
        self.assertFalse(errors, errors)
        with self.h.use_project("hq"):
            hq = self.h.inbox_read("boss")
        self.assertEqual(len(hq), 1)
        self.assertEqual(hq[0]["status"], "delivered")
        self.assertEqual([x for x in self.user_items() if x.get("id") == e["id"]], [])

    def test_timeout_inflight_kills_window_before_transfer_single_copy(self):
        self._reset_running()
        with self.h.use_project("hq"):
            e = self.h.inbox_append("boss", "p1/boss", "timeout-inflight")
        self.h.time.sleep = self._orig_sleep
        self.assertTrue(self.h._inbox_reserve_sending("boss", e["id"]))
        self.h._mark_inflight("boss", e["id"])
        with self.h.use_project("hq"):  # 投递卡了十几分钟、进程还活着：仍算在途
            mk = self.h._inflight_path("boss", e["id"])
            if not mk.exists():
                self.h._mark_inflight("boss", e["id"])
            self.h._write_json_atomic(mk, {"pid": os.getpid(), "ts": time.time() - 900})
            self.assertEqual(self.h._inflight_active(), [mk])
        events = []
        orig_tmux = self.h.tmux
        def tmux_wrap(*a, **k):
            if a and a[0] == "kill-window":
                events.append("kill")
            return orig_tmux(*a, **k)
        self.h.tmux = tmux_wrap
        orig_save = self.h.user_inbox_save_locked
        def save_wrap(data):
            if data.get("items"):
                events.append("transfer")
            return orig_save(data)
        self.h.user_inbox_save_locked = save_wrap
        os.environ["HUB_PAUSE_SENDING_WAIT_SEC"] = "0.15"
        try:
            self.h._chief_pause(manual=True)
        finally:
            os.environ.pop("HUB_PAUSE_SENDING_WAIT_SEC", None)
            self.h.user_inbox_save_locked = orig_save
        ui = [x for x in self.user_items() if x.get("id") == e["id"]]
        with self.h.use_project("hq"):
            hq = [x for x in self.h.inbox_read("boss") if x.get("id") == e["id"]]
        self.assertEqual(len(ui), 1)
        self.assertEqual(hq, [])
        self.assertIn("kill", events)
        self.assertIn("transfer", events)
        self.assertLess(events.index("kill"), events.index("transfer"))

    def test_deliver_pass_rereads_registry_before_reserve_and_skips_paused(self):
        self._reset_running()
        with self.h.use_project("hq"):
            e = self.h.inbox_append("boss", "p1/boss", "old-snapshot")
            with self.h.locked():
                r = self.h.reg()
                r["agents"]["boss"]["stopped"] = True
                self.h.save(self.h.AGENTS, r)
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h._capture = lambda n, history=0: ""
        self.h.deliver_pass = self.real_deliver_pass
        pasted = []
        self.h._paste = lambda to, entry: pasted.append(entry["id"]) or True
        real_reg = self.h.reg
        calls = {"n": 0}
        def old_snapshot_reg():
            calls["n"] += 1
            r = real_reg()
            if calls["n"] <= 2:
                r = copy.deepcopy(r)
                r["agents"]["boss"].pop("stopped", None)
            return r
        self.h.reg = old_snapshot_reg
        try:
            self.h.deliver_pass(confirm_sec=0)
        finally:
            self.h.reg = real_reg
        self.assertEqual(pasted, [])
        with self.h.use_project("hq"):
            ent = self.h.inbox_read("boss")[0]
        self.assertEqual(ent["id"], e["id"])
        self.assertEqual(ent["status"], "queued")
        self.assertEqual(ent.get("tries", 0), 0)

    def test_concurrent_sends_while_paused_no_loss(self):
        n = 12
        barrier = threading.Barrier(n)
        errs = []
        def send(i):
            try:
                barrier.wait(5)
                self.h.deliver("boss", f"m{i}", sender="p1/boss")
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=send, args=(i,)) for i in range(n)]
        for t in ts: t.start()
        for t in ts: t.join(10)
        self.assertFalse(errs, errs)
        ui = self.user_items()
        self.assertEqual(sorted(e["text"] for e in ui), sorted(f"m{i}" for i in range(n)))
        self.assertEqual(len({e["id"] for e in ui}), n)
        self.assertEqual(self.hq_inbox(), [])


class UIPauseInterfaceTest(ChiefBase):
    def setUp(self):
        super().setUp()
        self.ui = util.load_module(util.ROOT / "ui.py", self.env)

    def test_sidebar_chief_hint_dismiss_and_manual_pause(self):
        d = self.ui.sidebar_payload()
        self.assertTrue(d["chief"]["paused"])
        self.assertTrue(d["chief"]["default_paused"])
        self.assertFalse(d["chief_hint"]["show"])
        run(self.h, "project", "new", "p1")
        run(self.h, "project", "new", "p2")
        d = self.ui.sidebar_payload()
        self.assertTrue(d["chief_hint"]["show"])
        self.assertEqual(d["user_unread"], 0)
        self.assertEqual(self.ui.action({"act": "chief_hint_dismiss"}), "已暂不提示")
        self.assertTrue(self.h.hubconfig.load()["chief_hint_dismissed"])
        d = self.ui.sidebar_payload()
        self.assertFalse(d["chief_hint"]["show"])
        self.assertTrue(d["chief_hint"]["dismissed"])
        # 手动暂停过的老用户不弹
        cfg = self.h.hubconfig.load(); cfg["chief_hint_dismissed"] = False; self.h.hubconfig.save(cfg)
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg(); a = r["agents"]["boss"]
                a.pop("default_paused", None); a["stopped"] = True; a["paused_by_user"] = True
                self.h.save(self.h.AGENTS, r)
        d = self.ui.sidebar_payload()
        self.assertFalse(d["chief_hint"]["show"])
        self.assertTrue(d["chief"]["manual_paused"])

    def test_ui_mark_read_also_prunes_old_read_items(self):
        items = []
        for i in range(205):
            items.append({"id": f"r{i:03d}", "project": "p1", "from": "p1/boss",
                          "session": "boss", "to": "boss", "ts": "2026-12-23 08:00:00",
                          "text": f"read-{i}", "read": True})
        items.append({"id": "u1", "project": "p1", "from": "p1/boss", "session": "boss",
                      "to": "boss", "ts": "2026-12-23 09:00:00", "text": "u1", "read": False})
        p = self.root / "state" / "user_inbox.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"items": items}, ensure_ascii=False))
        self.assertEqual(self.ui.user_inbox_mark_read("u1"), 1)
        d = json.loads(p.read_text())
        items = d["items"]
        self.assertEqual(sum(1 for e in items if e.get("read")), 200)
        self.assertEqual(sum(1 for e in items if not e.get("read")), 0)
        self.assertEqual(items[-1]["id"], "u1")
        self.assertTrue(items[-1]["read"])

    def test_user_inbox_api_and_mark_read(self):
        os.environ["HUB_AGENT"] = "boss"
        run(self.h, "send", "boss", "给用户的消息")
        d = self.ui.user_inbox_payload()
        self.assertEqual(len(d["items"]), 1)
        self.assertEqual(d["unread"], 1)
        eid = d["items"][0]["id"]
        self.assertEqual(self.ui.action({"act": "user_inbox_read", "id": eid}), "已标记已读")
        d = self.ui.user_inbox_payload()
        self.assertTrue(d["items"][0]["read"])
        self.assertEqual(d["unread"], 0)
        self.assertEqual(self.ui.action({"act": "user_inbox_read", "id": "nope"}), "没有这条未读消息")

    def test_chief_actions_call_hub_and_project_new_boss_model(self):
        calls = []
        orig = self.ui.sh
        self.ui.sh = lambda *a, **k: calls.append((a, k)) or "ok"
        try:
            self.assertEqual(self.ui.action({"act": "chief_pause"}), "ok")
            self.assertEqual(calls[-1][0][1:], ("chief", "pause"))
            self.assertEqual(self.ui.action({"act": "chief_resume"}), "ok")
            self.assertEqual(calls[-1][0][1:], ("chief", "resume"))
            self.assertEqual(self.ui.action({"act": "project_new", "name": "p9",
                                             "boss_provider": "claude", "boss_model": "m-9",
                                             "workdir": "/x", "mkdir": True}), "ok")
            args = calls[-1][0]
            self.assertIn("--boss-model", args)
            self.assertEqual(args[args.index("--boss-model") + 1], "m-9")
        finally:
            self.ui.sh = orig
        run(self.h, "project", "new", "p3", "--boss-provider", "claude", "--boss-model", "boss-m")
        with self.h.use_project("p3"):
            self.assertEqual(self.h.reg()["agents"]["boss"]["model"], "boss-m")


class PromptSourceTest(unittest.TestCase):
    def test_hub_md_has_paused_authorization_rule_and_help_lists_chief(self):
        txt = (util.ROOT / "HUB.md").read_text()
        self.assertIn("大总管暂停时", txt)
        self.assertIn("hub send hq/boss", txt)
        self.assertIn("回复同意后再做，不能自己决定", txt)
        src = (util.ROOT / "hub").read_text()
        self.assertIn('"chief": cmd_chief', src)
        for fn in ("user_inbox_payload", "user_inbox_unread", "user_inbox_mark_read"):
            self.assertNotIn(f"def {fn}(", src)
        self.assertIn("def user_inbox_payload(", (util.ROOT / "ui.py").read_text())


if __name__ == "__main__":
    unittest.main()
