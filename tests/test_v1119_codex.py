"""codex 沙箱只能写项目目录：标记完成后给总管的通知必须照样送到；doctor 能查出送不到的情况。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import util


class CodexDoneNoticeTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"), "HUB_TMP_DIR": str(self.root / "tmp"),
                    "HUB_AGENT": "cx", "HUB_NOTIFY": "0", "HUB_DELIVERD_AUTO": "0"})
        self.env = {k: str(v) for k, v in env.items() if v is not None}
        self.old = dict(os.environ)
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, str(v))
        self.h = util.load_module(util.ROOT / "hub", env)
        h = self.h
        h.HOME.mkdir(parents=True, exist_ok=True)
        (self.root / "backup").mkdir(exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        h.save(h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "model": "x", "cwd": str(self.root)},
            "cx": {"kind": "codex", "model": "x", "cwd": str(self.root)}}})
        self.work = Path(tempfile.mkdtemp(prefix="work-codex-"))
        self.glob = h.projects.ROOT / "state"
        self.glob.mkdir(parents=True, exist_ok=True)
        self.assertNotEqual(self.glob, h.HOME / "state")

    def tearDown(self):
        self.glob.chmod(0o755)
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.root)
        util.safe_rmtree(self.work)

    def hub(self, *a):
        e = {k: v for k, v in os.environ.items()}
        return subprocess.run([sys.executable, str(util.ROOT / "hub"), *a], env=e, cwd=self.root,
                              capture_output=True, text=True, timeout=40)

    def boss_box(self):
        return [e["text"] for e in self.h.inbox_read("boss")]

    def add_done(self, tid=1, who="cx", ts=None, to="boss"):
        ts = ts or time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 120))
        d = self.h.load(self.h.TASKS, {"next": 1, "items": []})
        d["items"].append({"id": tid, "title": "t", "owner": "cx", "status": "完成", "done_ts": ts,
                           "notes": [f"{ts} {who}: 好了"], **({"done_notice": {"to": to, "by": who}} if to else {})})
        d["next"] = tid + 1
        self.h.save(self.h.TASKS, d)

    def test_done_reaches_boss_when_global_state_is_not_writable(self):
        ph = self.make_project()
        os.environ.update(HUB_PROJECT="p1", HUB_HOME=str(ph), HUB_AGENT="cx")
        self.assertEqual(self.hub("task", "add", "审查", "--to", "cx").returncode, 0)
        self.glob.chmod(0o555)  # 等同 codex 沙箱：全局目录写不了，项目目录写得了
        r = self.hub("task", "done", "1", "审查完成")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.strip(), "")
        self.glob.chmod(0o755)
        with self.h.use_project("p1"):
            self.assertEqual(self.boss_box(), ["任务 #1 完成（cx）：审查完成"])
            # 电脑弹通知的记录也在，由本项目投递器取走，只取一次
            self.assertEqual([e["task_id"] for e in self.h._notify_drain_events()], [1])
            self.assertEqual(self.h._notify_drain_events(), [])
            self.assertEqual(self.h.lost_done_notices(), [])

    def test_done_in_hq_goes_through_outbox(self):
        # 大总管项目发通知要用全局的锁，沙箱里写不了：由投递器代发，doctor 不当成丢失
        self.assertEqual(self.hub("task", "add", "审查", "--to", "cx").returncode, 0)
        self.glob.chmod(0o555)
        r = self.hub("task", "done", "1", "审查完成")
        self.glob.chmod(0o755)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.h.lost_done_notices(), [])
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.boss_box(), ["任务 #1 完成（cx）：审查完成"])

    def test_done_still_reaches_boss_when_notify_record_fails(self):
        self.assertEqual(self.hub("task", "add", "审查", "--to", "cx").returncode, 0)
        (self.h._notify_event_path().with_suffix(".lock")).mkdir(parents=True)  # 连项目里也记不上
        r = self.hub("task", "done", "1", "审查完成")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.boss_box(), ["任务 #1 完成（cx）：审查完成"])
        self.assertIn("照常发送", r.stderr)

    def make_project(self, name="p1"):
        r = subprocess.run([sys.executable, str(util.ROOT / "hub"), "project", "new", name, "--workdir", str(self.work)],
                           env=dict(os.environ, HUB_AGENT=""), capture_output=True, text=True, timeout=40)
        ph = self.h.projects.project_dir(name)
        self.assertTrue((ph / "agents.json").exists(), r.stdout + r.stderr)
        d = json.loads((ph / "agents.json").read_text())
        d["boss"] = "boss"
        d["agents"]["boss"] = {"kind": "claude", "cwd": str(self.root)}
        d["agents"]["cx"] = {"kind": "codex", "cwd": str(self.root)}
        (ph / "agents.json").write_text(json.dumps(d))
        (ph / "inbox").mkdir(exist_ok=True)
        return ph

    def test_message_to_unwritable_project_goes_through_outbox(self):
        ph = self.make_project()
        os.environ.update(HUB_PROJECT="p1", HUB_HOME=str(ph), HUB_AGENT="cx")
        hq_inbox = self.h.INBOX
        hq_inbox.mkdir(parents=True, exist_ok=True)
        hq_inbox.chmod(0o555); self.glob.chmod(0o555)
        try:
            r = self.hub("send", "hq/boss", "申请授权")
        finally:
            hq_inbox.chmod(0o755); self.glob.chmod(0o755)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("由投递器代发", r.stdout)
        self.assertEqual(self.boss_box(), [])
        with self.h.use_project("p1"):
            self.assertEqual(self.h.outbox_tick(), 1)
            self.assertEqual(self.h._outbox_read(), [])
            self.assertEqual(self.h.outbox_tick(), 0)
        got = self.h.inbox_read("boss")
        self.assertEqual([(e["from"], e["text"]) for e in got], [("p1/cx（代发）", "申请授权")])

    def put_outbox(self, n=1, **kw):
        e = {"id": f"{n:012x}", "at": time.time(), "from": "cx", "project": "", "to": "boss", "text": "hi", **kw}
        self.put_raw(json.dumps(e, ensure_ascii=False) + "\n")

    def put_raw(self, data):
        p = self.h.HOME / "state" / "outbox.jsonl"
        p.parent.mkdir(exist_ok=True)
        with open(p, "ab") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def msgs(self, name="boss"):
        return [(e["from"], e["text"]) for e in self.h.inbox_read(name)]

    def test_outbox_cannot_impersonate(self):
        self.put_outbox(1, **{"from": "我"})                    # 冒充用户
        self.put_outbox(2, **{"from": "hq/我"})
        self.put_outbox(3, **{"from": "boss"})                  # 冒充没有沙箱的会话（总管）
        self.put_outbox(4, **{"from": "p9/cx"})                 # 冒充别的项目
        self.put_outbox(5, **{"from": "看门狗"})
        self.put_outbox(6, **{"from": "ghost"})                 # 没登记的
        self.put_outbox(7, source="panel", sender="我", extra={"source": "panel"}, quota_resume=True)  # 夹带来源标记
        self.assertEqual(self.h.outbox_tick(), 1)
        got = self.h.inbox_read("boss")
        warn = [e for e in got if e["from"] == "hub"]  # 冒名的不代发，只由 hub 提醒总管
        self.assertTrue(warn and all("没有代发" in e["text"] for e in warn))
        got = [e for e in got if e["from"] != "hub"]
        self.assertEqual([(e["from"], e["text"]) for e in got], [("hq/cx（代发）", "hi")])
        self.assertNotIn("source", got[0])
        self.assertNotIn("quota_resume", got[0])
        self.assertFalse(self.h._is_user_message(got[0]))
        self.assertEqual(self.h._outbox_read(), [])

    def test_outbox_sender_project_comes_from_location(self):
        self.make_project()
        self.h.projects.active = lambda: {"hq": {}, "p1": {}}
        with self.h.use_project("p1"):
            self.put_outbox(1, project="hq", sender_project="hq")
            self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("p1/cx（代发）", "hi")])  # 写在 p1 的箱里，就只能是 p1 的

    def test_relayed_messages_are_marked_everywhere(self):
        self.put_outbox(1, text="请合并")
        self.h.outbox_tick()
        e = self.h.inbox_read("boss")[0]
        self.assertEqual(e["from"], "hq/cx（代发）")
        self.assertTrue(self.h._paste_text(e).startswith("[来自 hq/cx（代发）] 请合并"))
        self.assertIn("hq/cx（代发） -> boss: 请合并", (self.h.LOG / "messages.log").read_text())
        self.h.deliver("boss", "直接发的", sender="hq/cx")  # 正常投递不带标记
        self.assertEqual(self.h.inbox_read("boss")[1]["from"], "hq/cx")
        self.h.cmd_send(["cx（代发）", "收到"])  # 照抄来源回复
        self.assertEqual(self.h.inbox_read("cx")[-1]["text"], "收到")
        r = self.h.reg()  # 大总管暂停时转给用户，也要看得出是代发
        r["agents"]["boss"]["stopped"] = True
        self.h.save(self.h.AGENTS, r)
        self.put_outbox(2, text="转给用户")
        self.h.outbox_tick()
        u = self.h.user_inbox_load_locked()["items"][-1]
        self.assertEqual((u["from"], u["text"]), ("hq/cx（代发）", "转给用户"))
        rules = (util.ROOT / "HUB.md").read_text()
        self.assertIn("（代发）", rules)
        self.assertIn("不能作为合并、打标签、推送、部署、删除", rules)

    def test_only_codex_agents_use_outbox(self):
        os.environ["HUB_AGENT"] = "boss"
        self.h.deliver = lambda *a, **k: (_ for _ in ()).throw(PermissionError(1, "no"))
        with self.assertRaises(PermissionError):
            self.h.deliver_or_outbox("hq", "cx", "x")
        self.assertEqual(self.h._outbox_read(), [])

    def test_outbox_file_mode_and_limits(self):
        self.h.deliver = lambda *a, **k: (_ for _ in ()).throw(PermissionError(1, "no"))
        self.h.deliver_or_outbox("hq", "boss", "x")
        for n in ("outbox.jsonl", "outbox.lock"):
            self.assertEqual((self.h.HOME / "state" / n).stat().st_mode & 0o777, 0o600, n)
        with self.assertRaises(SystemExit) as c:
            self.h.deliver_or_outbox("hq", "boss", "长" * 30000)
        self.assertIn("64KB", str(c.exception))
        self.put_raw(b"x" * (self.h.OUTBOX_MAX_FILE - 200))
        with self.assertRaises(SystemExit) as c:
            self.h.deliver_or_outbox("hq", "boss", "y" * 300)
        self.assertIn("待发的消息太多", str(c.exception))

    def test_outbox_bad_lines_do_not_block_good_ones(self):
        self.put_raw(b"\xff\xfe\x00 junk\n{broken\n[1,2]\nnull\n" + b"[" * 5000 + b"\n")
        self.put_outbox(1, at="soon")
        self.put_outbox(2, to="../x")
        self.put_outbox(3, text="")
        self.put_outbox(4, text=["a"])
        self.put_outbox(5, text="好消息")
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx（代发）", "好消息")])
        self.assertEqual((self.h.HOME / "state" / "outbox.jsonl").read_text(), "")
        self.assertIn("坏数据", (self.h.LOG / "messages.log").read_text())

    def test_oversized_outbox_is_quarantined(self):
        self.put_outbox(1)
        self.put_raw(b"x" * (self.h.OUTBOX_MAX_FILE + 10))
        self.assertEqual(self.h.outbox_tick(), 0)
        bad = list((self.h.HOME / "state").glob("outbox.bad-*"))
        self.assertEqual(len(bad), 1)
        self.assertIn("已隔离", self.msgs()[0][1])
        self.assertIn("隔离", self.h.outbox_findings()[0])
        self.put_outbox(2)  # 隔离之后照常工作
        self.assertEqual(self.h.outbox_tick(), 1)

    def test_links_are_never_followed(self):
        st = self.h.HOME / "state"
        st.mkdir(exist_ok=True)
        victim = self.root / "victim"
        for make in (os.symlink, os.link):
            for name in ("outbox.jsonl", "outbox.lock", "outbox.tick", "outbox.tmp", "notify-events.jsonl", "notify-events.lock"):
                victim.write_text("重要内容")
                victim.chmod(0o644)
                if name != "outbox.jsonl":
                    self.put_outbox(1)
                make(victim, st / name)
                self.h.outbox_tick()
                self.h._notify_drain_events()
                try:
                    self.h.notify_task_done({"id": 1, "done_ts": "x"})
                except OSError:
                    pass
                self.assertEqual(victim.read_text(), "重要内容", (make.__name__, name))
                self.assertEqual(victim.stat().st_mode & 0o777, 0o644, (make.__name__, name))
                for f in list(st.glob("outbox*")) + list(st.glob("notify-events*")):
                    f.unlink()
        # 整个 state 目录被换成链接也不跟过去
        other = self.root / "other"
        other.mkdir()
        st.rename(self.root / "state-old")
        os.symlink(other, st)
        (other / "outbox.jsonl").write_text(json.dumps({"id": "0" * 12, "at": 1, "from": "cx", "project": "", "to": "boss", "text": "x"}) + "\n")
        self.assertEqual(self.h.outbox_tick(), 0)
        self.assertEqual([p.name for p in other.iterdir()], ["outbox.jsonl"])

    def test_fifo_does_not_hang(self):
        (self.h.HOME / "state").mkdir(exist_ok=True)
        os.mkfifo(self.h.HOME / "state" / "outbox.jsonl")
        t = time.time()
        self.assertEqual(self.h.outbox_tick(), 0)
        self.assertLess(time.time() - t, 3)

    def test_no_duplicate_after_crash_between_send_and_cleanup(self):
        self.put_outbox(1)
        real = self.h._outbox_store
        self.h._outbox_store = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())  # 送出后、清理前被杀
        with self.assertRaises(KeyboardInterrupt):
            self.h.outbox_tick()
        self.h._outbox_store = real
        self.assertEqual(len(self.msgs()), 1)
        self.h.outbox_tick()
        self.assertEqual(len(self.msgs()), 1)
        self.assertEqual(self.h._outbox_read(), [])

    def test_no_duplicate_when_permission_error_comes_after_write(self):
        real = self.h.deliver
        def half(*a, **k):
            real(*a, **k)
            raise PermissionError(1, "写到一半")
        self.h.deliver = half
        self.h._tmux_blocked = lambda: True  # 沙箱里连不上 tmux
        self.h.deliver_or_outbox("hq", "boss", "只要一份")
        self.h.deliver = real
        self.h.outbox_tick()
        self.assertEqual(self.msgs(), [("hq/cx（代发）", "只要一份")])

    def test_one_failure_does_not_block_others(self):
        self.put_outbox(1, to="nobody")
        self.put_outbox(2, project="no-such")
        self.put_outbox(3, text="会炸")
        self.put_outbox(4, text="写不了")
        self.put_outbox(5, text="正常")
        real = self.h.deliver
        def flaky(to, msg, **k):
            if msg == "会炸":
                raise RuntimeError("boom")
            if msg == "写不了":
                raise PermissionError(1, "no")
            return real(to, msg, **k)
        self.h.deliver = flaky
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx（代发）", "正常")])
        back = [t for _, t in self.msgs("cx")]
        self.assertEqual(len(back), 3)
        self.assertTrue(all("没送出去" in x and "原文" in x for x in back))
        self.assertEqual([e["text"] for e in self.h._outbox_read()], ["写不了"])  # 留着下轮再试
        self.h.deliver = real
        self.assertEqual(self.h.outbox_tick(), 1)

    def test_rename_and_delete_do_not_lose_messages(self):
        self.put_outbox(1, text="改名前写的")
        r = self.h.reg()
        r["agents"]["cx2"] = r["agents"].pop("cx")
        self.h.save(self.h.AGENTS, r)
        self.h.outbox_rename("cx", "cx2")
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx2（代发）", "改名前写的")])
        self.put_outbox(2, text="删除前写的")  # cx 已不在登记表里
        self.assertEqual(self.h.outbox_tick(), 0)
        self.assertEqual(self.msgs()[-1][0], "hub")
        self.assertIn("删除前写的", self.msgs()[-1][1])

    def test_rename_command_moves_inbox_and_outbox(self):
        self.h.inbox_append("cx", "hq/boss", "还没送到")
        self.put_outbox(1, text="还没代发")
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")  # 绝不碰真窗口
        self.h.cmd_rename(["cx", "cx2"])
        self.assertEqual([(e["to"], e["text"], e["status"]) for e in self.h.inbox_read("cx2")], [("cx2", "还没送到", "queued")])
        self.assertFalse((self.h.INBOX / "cx.jsonl").exists())
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx2（代发）", "还没代发")])
        self.h.reconcile_current()
        self.assertEqual(len(self.h.inbox_read("cx2")), 1)

    @unittest.skipUnless(shutil.which("tmux"), "需要 tmux")
    def test_first_session_after_boot_gets_full_size(self):
        h = self.h  # 独立 socket，服务还没起来
        self.assertNotEqual(h.tmux("list-sessions").returncode, 0)
        h._saver_cmd = lambda: "sleep 60"
        try:
            h.ensure_session()
            h.tmux("new-window", "-d", "-t", h.SESSION, "-n", "w", "sleep 60")
            out = h.tmux("list-windows", "-t", h.SESSION, "-F", "#{window_name} #{window_width}x#{window_height} #{history_limit}").stdout
            self.assertIn("w 120x40 10000", out)
            self.assertIn("_saver 120x40", out)
        finally:
            h.tmux("kill-server")

    def test_rename_killed_midway_heals(self):
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.inbox_append("cx", "hq/boss", "改名前排队的")
        self.put_outbox(1, text="改名前待发的")
        real = self.h.inbox_rename
        self.h.inbox_rename = lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())  # 登记表写完就被杀
        with self.assertRaises(KeyboardInterrupt):
            self.h.cmd_rename(["cx", "cx2"])
        self.h.inbox_rename = real
        self.assertEqual(self.h.outbox_tick(), 0)  # 还没归并也不会当成来历不明丢掉
        self.h.settle_renames()
        self.assertEqual([e["text"] for e in self.h.inbox_read("cx2")], ["改名前排队的"])
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx2（代发）", "改名前待发的")])

    def test_message_sent_to_old_name_during_rename(self):
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.cmd_rename(["cx", "cx2"])
        self.h.cmd_rename(["cx2", "cx3"])
        e = self.h.inbox_append("cx", "hq/boss", "发的时候正好改名")  # 发送方拿的是改名前的登记表
        self.h.settle_renames()
        self.h.settle_renames()
        self.assertEqual([(x["id"], x["to"]) for x in self.h.inbox_read("cx3")], [(e["id"], "cx3")])
        self.assertFalse((self.h.INBOX / "cx.jsonl").exists())
        r = self.h.reg()  # 旧名字又新建了会话：它的消息归它自己
        r["agents"]["cx"] = {"kind": "codex", "model": "x", "cwd": str(self.root)}
        self.h.save(self.h.AGENTS, r)
        self.h.inbox_append("cx", "hq/boss", "给新的 cx")
        self.h.settle_renames()
        self.assertEqual([x["text"] for x in self.h.inbox_read("cx")], ["给新的 cx"])
        self.assertNotIn("cx", self.h.reg()["renamed"])

    def test_removed_then_recreated_name_does_not_get_old_messages(self):
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.cmd_rename(["cx", "cx2"])
        self.h.inbox_append("cx", "hq/boss", "给原来那个会话的")  # 迟到，投递器还没来得及归并
        self.h.cmd_rm(["cx2"])
        r = self.h.reg()
        r["agents"]["cx2"] = {"kind": "codex", "model": "x", "cwd": str(self.root)}  # 马上重建同名会话
        self.h.save(self.h.AGENTS, r)
        self.h.settle_renames()
        self.assertEqual(self.h.inbox_read("cx2"), [])

    def test_failure_notice_and_rename_do_not_interleave(self):
        import threading
        self.put_outbox(1, to="nobody", text="发不出去的")
        real, started, th = self.h._outbox_store, threading.Event(), []
        def store(d, entries):  # 刚清掉记录、还没写回告时，另一个 hub 进程来改名
            real(d, entries)
            if not th:
                code = ("import sys, os; sys.path.insert(0, 'tests'); import util; "
                        f"h = util.load_hub({dict(self.env, HUB_HOME=None, HUB_PROJECT=None)!r}); h.tmux = lambda *a, **k: None; h.cmd_rename(['cx', 'cx2'])")
                th.append(subprocess.Popen([sys.executable, "-c", code], cwd=str(util.ROOT), env=dict(os.environ),
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
                time.sleep(1.5)
        self.h._outbox_store = store
        self.h.outbox_tick()
        out = th[0].communicate(timeout=30)[0]
        self.assertEqual(th[0].returncode, 0, out)
        self.assertIn("发不出去的", "".join(t for _, t in self.msgs("cx2")))
        self.assertEqual(self.msgs("cx"), [])

    def test_rename_while_relaying_does_not_lose_message(self):
        self.put_outbox(1, text="正在改名")
        real = self.h._outbox_load
        def load_then_rename(d):  # 投递器刚读完待发箱，会话就改了名
            got = real(d)
            self.h._outbox_load = real
            r = self.h.reg()
            r["agents"]["cx2"] = r["agents"].pop("cx")
            self.h.save(self.h.AGENTS, r)
            self.h._outbox_store(d, [dict(e, **{"from": "cx2"}) for e in got[0]])
            return got
        self.h._outbox_load = load_then_rename
        self.assertEqual(self.h.outbox_tick(), 0)
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertEqual(self.msgs(), [("hq/cx2（代发）", "正在改名")])

    def test_unexpected_error_does_not_stop_the_round(self):
        self.h.outbox_tick = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        self.assertEqual(self.h.outbox_tick_safe(), 0)

    def test_notice_survives_crash_before_state_saved(self):
        self.h.notify_task_done({"id": 7, "done_ts": "x"})
        evs, acks = self.h._notify_peek_events()
        self.assertEqual([e["task_id"] for e in evs], [7])
        self.assertEqual(len(self.h._notify_peek_events()[0]), 1)  # 没确认就还在
        self.h.notify_task_done({"id": 8, "done_ts": "x"})       # 处理期间又来一条
        self.h._notify_ack_events(acks)
        self.assertEqual([e["task_id"] for e in self.h._notify_drain_events()], [8])
        self.assertEqual(self.h._notify_drain_events(), [])

    def test_per_round_limit(self):
        for i in range(25):
            self.put_outbox(i)
        self.assertEqual(self.h.outbox_tick(), 20)
        self.assertEqual(self.h.outbox_tick(), 5)

    def test_doctor_reports_stuck_outbox(self):
        self.put_outbox(1)
        self.assertEqual(self.h.outbox_findings(), [])
        self.put_outbox(2, at=time.time() - 3600)
        self.assertIn("1 条消息", self.h.outbox_findings()[0])

    def test_events_recorded_by_old_version_are_still_picked_up(self):
        (self.glob / "notify-events.jsonl").write_text(json.dumps({"id": "old1", "kind": "task_done", "task_id": 9}) + "\n")
        self.h.notify_task_done({"id": 2, "done_ts": "x"})
        self.assertEqual(sorted(e["task_id"] for e in self.h._notify_drain_events()), [2, 9])
        self.assertEqual(self.h._notify_drain_events(), [])

    def test_doctor_sandbox_scope(self):
        self.h.pane_pids = lambda: {}
        self.assertEqual(self.h.codex_notice_findings(), [])
        self.h._codex_writable_roots = lambda: [str(self.root / "tmp")]
        out = self.h.codex_notice_findings()
        self.assertEqual(len(out), 1)
        self.assertIn("沙箱不让写", out[0])
        self.assertIn("cx", out[0])

    def test_doctor_running_codex_started_without_project_dir(self):
        self.h.pane_pids = lambda: {"cx": "10"}
        home = os.path.realpath(self.h.HOME)
        def table(cmd):
            self.h._process_table = lambda: {"10": ("1", "zsh -c codex-launch.sh"), "11": ("10", "node wrapper"),
                                             "12": ("11", cmd), "99": ("1", "/x/codex -s workspace-write")}
        table("/opt/bin/codex -s workspace-write")
        out = self.h.codex_notice_findings()
        self.assertEqual(len(out), 1)
        self.assertIn("请停止后再恢复", out[0])
        table(f'/opt/bin/codex resume x -c sandbox_workspace_write.writable_roots=["{home}"]')
        self.assertEqual(self.h.codex_notice_findings(), [])
        table("/opt/bin/codex -s danger-full-access")
        self.assertEqual(self.h.codex_notice_findings(), [])

    def test_doctor_finds_lost_done_notice(self):
        self.add_done(12)
        out = self.h.lost_done_notices()
        self.assertEqual(len(out), 1)
        self.assertIn("任务 #12 已由 cx 完成，但总管 boss 没收到通知", out[0])
        self.h.projects.active = lambda: {"hq": {}}  # doctor 逐个检查在用的项目
        self.assertTrue(any("#12" in x and "没收到通知" in x for x in self.h.doctor_findings()))
        self.h.inbox_append("boss", "cx", "任务 #123 完成（cx）")  # 编号相近的不算
        self.assertEqual(len(self.h.lost_done_notices()), 1)
        self.h.inbox_append("boss", "cx", "#12 已完成，补报")  # 手动补报过就不再提示
        self.assertEqual(self.h.lost_done_notices(), [])

    def test_doctor_lost_notice_no_false_alarm(self):
        self.add_done(1, who="boss", to=None)  # 总管自己标完成，本来就不通知；旧版本完成的任务也没有这项记录
        self.add_done(3, to="old-boss")  # 当时的总管已经不在了
        self.add_done(4, ts=time.strftime("%Y-%m-%d %H:%M:%S"))  # 刚完成，通知可能还在路上
        self.add_done(2, ts="2020-01-01 00:00:00")  # 很久以前的不翻旧账
        self.assertEqual(self.h.lost_done_notices(), [])

    def test_doctor_checks_the_boss_at_that_time(self):
        self.add_done(5)
        self.h.inbox_append("boss", "hq/cx", "任务 #5 完成（cx）：好了")
        r = self.h.reg()  # 之后换了总管
        r["agents"]["newboss"] = dict(r["agents"]["boss"])
        r["boss"] = "newboss"
        self.h.save(self.h.AGENTS, r)
        self.assertEqual(self.h.lost_done_notices(), [])
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.cmd_rename(["boss", "oldboss"])  # 旧总管改了名，照样找得到
        self.assertEqual(self.h.lost_done_notices(), [])

    def test_done_records_who_should_be_told(self):
        ph = self.make_project()
        os.environ.update(HUB_PROJECT="p1", HUB_HOME=str(ph), HUB_AGENT="cx")
        self.hub("task", "add", "审查", "--to", "cx")
        self.assertEqual(self.hub("task", "done", "1", "好了").returncode, 0)
        self.assertEqual(json.loads((ph / "tasks.json").read_text())["items"][0]["done_notice"], {"to": "boss", "by": "cx"})

    def test_doctor_ack_marks_known_once(self):
        self.h.projects.active = lambda: {"hq": {}}
        self.add_done(6)
        self.add_done(7)
        self.assertEqual(self.h.doctor_ack(), 2)
        self.assertEqual(self.h.lost_done_notices(), [])
        self.assertEqual(self.h.doctor_ack(), 0)
        self.add_done(8)  # 之后新丢的照样报
        self.assertEqual(len(self.h.lost_done_notices()), 1)


if __name__ == "__main__":
    unittest.main()
