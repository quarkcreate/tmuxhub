"""删除会话：收件箱存档到 inbox/removed，重建同名不继承；投递锁/项目锁顺序；总管与未代发消息。"""
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import util


class RmArchiveTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")  # 绝不碰真 tmux
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "cx": {"kind": "codex", "cwd": str(self.tmp)},
            "w2": {"kind": "codex", "cwd": str(self.tmp)}}})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _rm(self, name):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.cmd_rm([name])
        return out.getvalue()

    def _entry(self, eid, status, text, read=False):
        return {"id": eid, "from": "hq/boss", "to": "cx", "ts": "2026-12-23 10:00:00",
                "text": text, "status": status, "tries": 0,
                "delivered_ts": "2026-12-23 10:00:01" if status == "delivered" else None,
                "read": read}

    def test_delete_archives_complete_inbox_and_recreated_name_starts_clean(self):
        entries = [
            self._entry("d1", "delivered", "历史已送达", read=True),
            self._entry("q1", "queued", "还没送达一"),
            self._entry("s1", "sending", "正在送"),
            self._entry("f1", "failed", "送失败"),
        ]
        self.h.inbox_write("cx", entries)
        raw = (self.h.INBOX / "cx.jsonl").read_bytes()
        out = self._rm("cx")
        self.assertIn("已移除 cx", out)
        self.assertIn("有 3 条没送达的消息已存档", out)
        self.assertFalse((self.h.INBOX / "cx.jsonl").exists())
        removed = self.h.INBOX / "removed"
        files = list(removed.glob("cx-*.jsonl"))
        self.assertEqual(len(files), 1, list(removed.iterdir()))
        self.assertRegex(files[0].name, r"^cx-\d{8}-\d{6}-\d{6}(?:-\d+)?\.jsonl$")
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)
        # 历史 + 未送达原样一起存，内容完整
        self.assertEqual(files[0].read_bytes(), raw)
        self.assertEqual([e["id"] for e in self.h.inbox_read("cx")], [])
        archived = [json.loads(l) for l in files[0].read_text().splitlines() if l.strip()]
        self.assertEqual([e["id"] for e in archived], ["d1", "q1", "s1", "f1"])
        self.assertEqual(archived[0]["text"], "历史已送达")
        # 重建同名会话：收不到旧消息，只收到新消息
        r = self.h.reg()
        r["agents"]["cx"] = {"kind": "codex", "cwd": str(self.tmp)}
        self.h.save(self.h.AGENTS, r)
        self.h.inbox_append("cx", "boss", "给新会话")
        self.assertEqual([e["text"] for e in self.h.inbox_read("cx")], ["给新会话"])
        self.assertNotIn("还没送达一", [e["text"] for e in self.h.inbox_read("cx")])

    def test_delivered_only_still_archived_without_prompt_and_no_inbox_no_archive(self):
        es = [self._entry("d1", "delivered", "旧历史", read=True)]
        self.h.inbox_write("cx", es)
        out = self._rm("cx")
        self.assertNotIn("没送达", out)
        self.assertNotIn("存档", out)
        files = list((self.h.INBOX / "removed").glob("cx-*.jsonl"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text().splitlines()[0])["text"], "旧历史")
        # 没有收件箱的会话：不建空存档、不提示
        before = sorted(p.name for p in (self.h.INBOX / "removed").iterdir())
        out2 = self._rm("w2")
        self.assertNotIn("没送达", out2)
        after = sorted(p.name for p in (self.h.INBOX / "removed").iterdir())
        self.assertEqual(after, before)

    def test_delete_waits_for_delivery_lock_without_error(self):
        self.h.inbox_write("cx", [self._entry("q1", "queued", "投递中删除")])
        lock_path = self.h.INBOX / ".deliver.lock"
        ready = self.tmp / "deliver-ready"
        release = self.tmp / "deliver-release"
        holder_code = (
            "import fcntl,os,sys,time\n"
            "f=open(sys.argv[1],'a+')\n"
            "fcntl.flock(f, fcntl.LOCK_EX)\n"
            "open(sys.argv[2],'w').write('1')\n"
            "while not os.path.exists(sys.argv[3]): time.sleep(0.02)\n"
        )
        holder = subprocess.Popen([sys.executable, "-c", holder_code, str(lock_path),
                                   str(ready), str(release)])
        try:
            end = time.time() + 5
            while not ready.exists() and time.time() < end:
                time.sleep(0.02)
            self.assertTrue(ready.exists(), "模拟投递锁没起来")
            result = {}
            started = threading.Event()

            def run_rm():
                started.set()
                try:
                    result["out"] = self._rm("cx")
                    result["ok"] = True
                except BaseException as e:
                    result["err"] = repr(e)
                    result["ok"] = False

            th = threading.Thread(target=run_rm, daemon=True)
            th.start()
            started.wait(2)
            time.sleep(0.15)
            self.assertTrue(th.is_alive(), "删除应等待投递锁结束")
            release.write_text("1")
            th.join(5)
            self.assertFalse(th.is_alive())
            self.assertTrue(result.get("ok"), result.get("err"))
            self.assertIn("有 1 条没送达的消息已存档", result["out"])
            self.assertEqual(len(list((self.h.INBOX / "removed").glob("cx-*.jsonl"))), 1)
        finally:
            release.write_text("1")
            try:
                holder.wait(timeout=5)
            except Exception:
                holder.kill()

    def test_delete_boss_reassigns_and_multi_hq_boss_archives(self):
        # 单项目总管：删除后顺位给下一个会话，收件箱照常存档
        self.h.inbox_write("boss", [self._entry("q1", "queued", "给总管")])
        out = self._rm("boss")
        self.assertIn("有 1 条没送达的消息已存档", out)
        self.assertEqual(self.h.reg()["boss"], "cx")
        self.assertEqual(len(list((self.h.INBOX / "removed").glob("boss-*.jsonl"))), 1)
        # 多项目 hq 大总管（隔离 root，假 tmux）
        root, env = util.isolated_root()
        try:
            for p in ("hq", "p1"):
                d = root / "projects" / p
                (d / "inbox").mkdir(parents=True, exist_ok=True)
                (d / "state").mkdir(parents=True, exist_ok=True)
            (root / "projects.json").write_text(json.dumps({"projects": {
                "hq": {"name": "hq", "title": "大总管", "dir": str(root / "projects" / "hq"),
                       "session": "hub-hq", "status": "active"},
                "p1": {"name": "p1", "title": "p1", "dir": str(root / "projects" / "p1"),
                       "session": "hub-p1", "status": "active"}}}))
            henv = {k: v for k, v in env.items() if v is not None}
            henv["HUB_PROJECT"] = "hq"
            hh = util.load_hub(henv)
            hh.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
            hh.save(hh.AGENTS, {"boss": "boss", "agents": {
                "boss": {"kind": "claude", "cwd": str(root)},
                "helper": {"kind": "codex", "cwd": str(root)}}})
            hh.inbox_write("boss", [{"id": "q2", "from": "p1/cx", "to": "boss", "ts": "t",
                                     "text": "给大总管", "status": "queued"}])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                hh.cmd_rm(["boss"])
            self.assertIn("有 1 条没送达的消息已存档", buf.getvalue())
            self.assertEqual(hh.reg()["boss"], "helper")
            hq_removed = root / "projects" / "hq" / "inbox" / "removed"
            self.assertEqual(len(list(hq_removed.glob("boss-*.jsonl"))), 1)
        finally:
            util.safe_rmtree(root)

    def test_removed_session_outbox_goes_to_boss_by_existing_rule(self):
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)
        e = {"id": "a" * 12, "at": time.time(), "ts": self.h.NOW(), "from": "cx",
             "project": "", "to": "boss", "text": "这个会话还没代发的"}
        (self.h.HOME / "state" / "outbox.jsonl").write_text(json.dumps(e, ensure_ascii=False) + "\n")
        out = self._rm("cx")
        self.assertNotIn("Traceback", out)
        self.assertEqual(self.h.outbox_tick(), 0)
        boss_texts = [x.get("text", "") for x in self.h.inbox_read("boss")]
        self.assertTrue(any("待发箱里有一条消息没有代发" in t and "这个会话还没代发的" in t
                            for t in boss_texts), boss_texts)
        self.assertEqual(self.h._outbox_read(), [])

    def test_leftover_inbox_from_older_version_is_archived_on_add_and_rename(self):
        # 旧版本删除会话不搬收件箱：重新用这个名字时才存档
        self.h.inbox_write("gone", [self._entry("q1", "queued", "给旧 gone 的")])
        self.h.inbox_write("gone2", [self._entry("q2", "queued", "给旧 gone2 的")])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.cmd_add(["gone", "claude", "--cwd", str(self.tmp)])
        self.assertIn("gone", self.h.reg()["agents"], out.getvalue())
        self.assertIn("有 1 条没送达的消息，已存档", out.getvalue())
        self.assertEqual(self.h.inbox_read("gone"), [])
        self.h.inbox_write("w2", [self._entry("q3", "queued", "给 w2 的")])
        with contextlib.redirect_stdout(out):
            self.h.cmd_rename(["w2", "gone2"])
        self.assertEqual([e["text"] for e in self.h.inbox_read("gone2")], ["给 w2 的"])
        self.assertEqual(len(list((self.h.INBOX / "removed").glob("gone*.jsonl"))), 2)

    def _send_logged(self, to, text, ts, delivered):
        with self.h.inbox_locked():
            e = self.h._inbox_append_locked(to, "boss", text, ts=ts)
        if delivered:
            es = self.h.inbox_read(to)
            es[-1]["status"] = "delivered"
            self.h.inbox_write(to, es)
        self.h.LOG.mkdir(parents=True, exist_ok=True)
        with open(self.h.LOG / "messages.log", "a") as f:
            f.write(f"[{ts}] boss -> {to}: {text}\n")
        return e

    def _round(self):  # 投递器一轮里和收件箱有关的部分
        n = self.h.reconcile_current()
        self.h.settle_renames()
        return n

    def test_log_reconcile_does_not_resend_to_recreated_or_renamed_session(self):
        ago = lambda s: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - s))
        quiet = lambda: contextlib.redirect_stdout(io.StringIO())
        self._send_logged("cx", "办过的指令", ago(600), True)
        self._send_logged("cx", "没送达的指令", ago(300), False)
        self._rm("cx")
        self.assertEqual(self._round(), 0)
        with quiet():
            self.h.cmd_add(["cx", "codex", "--cwd", str(self.tmp)])
        self.assertEqual(self._round(), 0)
        self.assertEqual(self.h.inbox_read("cx"), [])  # 新会话一条旧指令都收不到
        self._rm("cx")
        self._send_logged("w2", "给 w2 的", ago(100), True)
        with quiet():
            self.h.cmd_rename(["w2", "cx"])  # 改成删过的名字，同样不能补回来
        self.assertEqual(self._round(), 0)
        self.assertEqual([e["text"] for e in self.h.inbox_read("cx")], ["给 w2 的"])

    def test_name_since_follows_a_rename(self):
        old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60))
        self._send_logged("cx", "旧指令", old, True)
        self._rm("cx")
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.cmd_add(["cx", "codex", "--cwd", str(self.tmp)])
            self.h.cmd_rename(["cx", "fresh"])  # 日志里发给 cx 的旧行会一起改成 fresh
        self.assertEqual(self._round(), 0)
        self.assertEqual(self.h.inbox_read("fresh"), [])
        self.assertNotIn("cx", self.h.reg()["name_since"])

    def test_log_reconcile_still_recovers_lost_message_after_recreate(self):
        self._send_logged("cx", "旧指令", "2026-01-01 00:00:00", True)
        self._rm("cx")
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.cmd_add(["cx", "codex", "--cwd", str(self.tmp)])
        later = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 2))
        with open(self.h.LOG / "messages.log", "a") as f:
            f.write(f"[{later}] boss -> cx: 真丢的新消息\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self._round(), 1)
        self.assertEqual([e["text"] for e in self.h.inbox_read("cx")], ["真丢的新消息"])

    def test_panel_has_no_unused_delete_action(self):
        self.assertNotIn('act == "rm"', (util.ROOT / "ui.py").read_text())


if __name__ == "__main__":
    unittest.main()
