"""1.1.20 后端小修：agy 回填超时/锁外；settle_renames 窗口改名；暂停通知独立；inbox_rename 去重。"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import util


class AgySaveTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.mark = self.tmp / "agy-called"
        os.environ["FAKE_AGY_MARK"] = str(self.mark)
        os.environ["PATH"] = f"{self.bin}:{self.old.get('PATH', '')}"
        self.home = self.tmp / "fakehome"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        self.h = util.load_hub(env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.calls = []
        real_save = self.h.save

        def rec_save(p, d):
            self.calls.append(p)
            return real_save(p, d)

        self.h.save = rec_save
        self.h._run_recover = lambda *a, **k: None
        self.h._backup_if_due = lambda *a, **k: None

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _fake_agy(self, body):
        p = self.bin / "agy"
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)

    def _agent(self, launched_at, sid=None):
        a = {"kind": "agy", "provider": "agy", "model": "x", "cwd": str(self.tmp),
             "launched_at": launched_at}
        if sid:
            a["session_id"] = sid
        return a

    def test_agy_list_timeout_returns_empty_and_save_still_happens(self):
        self._fake_agy('echo called > "$FAKE_AGY_MARK"\nsleep 5')
        self.h.AGY_LIST_TIMEOUT = 0.8
        t0 = time.time() - 30
        self.h.save(self.h.AGENTS, {"boss": None, "agents": {"ag": self._agent(t0)}})
        self.calls.clear()
        t = time.time()
        self.h.cmd_save([])
        elapsed = time.time() - t
        self.assertLess(elapsed, 2.5, "agy 超时应很快按拿不到处理")
        self.assertTrue(self.mark.exists(), "必须运行的是假 agy")
        self.assertTrue(self.calls, "超时也不能影响保存")
        self.assertNotIn("session_id", self.h.reg()["agents"]["ag"])

    def test_agy_list_runs_outside_project_lock(self):
        self._fake_agy('echo called > "$FAKE_AGY_MARK"\nsleep 5')
        self.h.AGY_LIST_TIMEOUT = 0.2
        t0 = time.time() - 30
        self.h.save(self.h.AGENTS, {"boss": None, "agents": {"ag": self._agent(t0)}})
        state = {"depth": 0}
        real_locked = self.h.locked

        @contextlib.contextmanager
        def tracked():
            state["depth"] += 1
            try:
                with real_locked():
                    yield
            finally:
                state["depth"] -= 1

        seen = []
        self.h.locked = tracked

        def fake_agy(t0, timeout=None):
            seen.append(state["depth"])
            return []

        self.h.agy_ids_since = fake_agy
        self.h.cmd_save([])
        self.assertEqual(seen, [0], "agy 列表调用时不能占着项目锁")

    def test_session_restarted_while_listing_is_not_given_the_old_id(self):
        t0 = time.time() - 40
        self.h.save(self.h.AGENTS, {"boss": None, "agents": {"ag": self._agent(t0)}})

        def listing(t, timeout=None):
            r = self.h.reg()
            r["agents"]["ag"]["launched_at"] = t0 + 30  # 查列表的这几秒里会话重启了
            self.h.save(self.h.AGENTS, r)
            return ["11111111-1111-1111-1111-111111111111"]

        self.h.agy_ids_since = listing
        self.h.cmd_save([])
        self.assertNotIn("session_id", self.h.reg()["agents"]["ag"])

    def test_agy_ids_since_parses_fake_output(self):
        t0 = time.time() - 40
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(t0 + 10))
        sid = "11111111-1111-1111-1111-111111111111"
        self._fake_agy('printf "%s\\n" "$FAKE_AGY_LINE"')
        os.environ["FAKE_AGY_LINE"] = f"{sid}  x  y  {stamp}"
        self.assertEqual(self.h.agy_ids_since(t0), [sid])
        self.h.save(self.h.AGENTS, {"boss": None, "agents": {"ag": self._agent(t0)}})
        self.h.cmd_save([])
        self.assertEqual(self.h.reg()["agents"]["ag"]["session_id"], sid)


class SettleRenameWindowTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "new", "agents": {
            "new": {"kind": "codex", "cwd": str(self.tmp)},
            "other": {"kind": "codex", "cwd": str(self.tmp)}}})
        r = self.h.reg()
        r["renamed"] = {"old": "new"}
        self.h.save(self.h.AGENTS, r)
        self.calls = []
        self.wins = {"old", "other"}

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _install_fake_tmux(self):
        def fake_tmux(*a, **k):
            self.calls.append(a)
            if a and a[0] == "list-windows":
                return subprocess.CompletedProcess(a, 0, " ".join(sorted(self.wins)) + "\n", "")
            if a and a[0] == "rename-window":
                old = a[2].split(":", 1)[-1]
                new = a[3]
                if old in self.wins and new not in self.wins:
                    self.wins.discard(old); self.wins.add(new)
                    return subprocess.CompletedProcess(a, 0, "", "")
                return subprocess.CompletedProcess(a, 1, "", "no such window")
            return subprocess.CompletedProcess(a, 0, "", "")
        self.h.tmux = fake_tmux

    def test_settle_renames_renames_old_window_once_without_closing(self):
        self._install_fake_tmux()
        self.h.settle_renames()
        renames = [a for a in self.calls if a and a[0] == "rename-window"]
        self.assertEqual(len(renames), 1, self.calls)
        self.assertEqual(renames[0][2], f"{self.h.SESSION}:old")
        self.assertEqual(renames[0][3], "new")
        self.assertFalse(any(a and a[0] in ("kill-window", "kill-pane", "kill-session") for a in self.calls))
        self.assertIn("new", self.wins)
        self.assertNotIn("old", self.wins)
        self.assertIn("other", self.wins)
        before = len(self.calls)
        self.h.settle_renames()  # 已经处理过，不再多起 tmux 子进程
        self.assertEqual(len(self.calls), before, "重复轮询不应再查/改 tmux")

    def test_renamed_back_and_again_is_checked_again(self):
        self._install_fake_tmux()
        self.h.settle_renames()
        r = self.h.reg()  # 改回 old
        r["agents"]["old"] = r["agents"].pop("new"); r["renamed"] = {"new": "old"}
        self.h.save(self.h.AGENTS, r)
        self.h.settle_renames()
        self.assertIn("old", self.wins)
        r["agents"]["new"] = r["agents"].pop("old"); r["renamed"] = {"old": "new"}  # 又改成 new，窗口没来得及改
        self.h.save(self.h.AGENTS, r)
        self.h.settle_renames()
        self.assertIn("new", self.wins)

    def test_no_rename_when_new_window_exists_or_old_not_in_registry(self):
        self.wins = {"old", "new"}
        self._install_fake_tmux()
        self.h.settle_renames()
        self.assertFalse(any(a and a[0].startswith("kill") for a in self.calls))
        self.assertFalse(any(a and a[0] == "rename-window" for a in self.calls))
        self.assertEqual(self.wins, {"old", "new"})  # 不关闭任何窗口

    def test_no_tmux_when_no_rename_record_or_old_still_registered(self):
        self._install_fake_tmux()
        r = self.h.reg(); r.pop("renamed", None); self.h.save(self.h.AGENTS, r)
        self.h.settle_renames()
        self.assertEqual(self.calls, [])
        r = self.h.reg(); r["renamed"] = {"old": "new"}; r["agents"]["old"] = {"kind": "codex"}
        self.h.save(self.h.AGENTS, r)
        self.h.settle_renames()
        self.assertEqual(self.calls, [])
        self.assertNotIn("old", self.h.reg().get("renamed", {}))


class ChiefPauseNoticeTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.root, env = util.isolated_root()
        env = {k: v for k, v in env.items() if v is not None}
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.PROJECT = "hq"
        self.h.MULTI = True
        self.h.HOME = self.h.projects.project_dir("hq")
        self.h.AGENTS = self.h.HOME / "agents.json"
        self.h.TASKS = self.h.HOME / "tasks.json"
        self.h.LOG = self.h.HOME / "log"
        self.h.INBOX = self.h.HOME / "inbox"
        self.h.QUOTA_STATE = self.h.HOME / ".quota_check.json"
        self.h.SESSION = self.h.projects.project_session("hq")
        for d in (self.h.HOME, self.h.LOG, self.h.INBOX, self.root / "state"):
            d.mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.root)},
            "cx": {"kind": "codex", "cwd": str(self.root)}}})
        self.h._chief_meta_save_locked({"paused_user_count": 0, "resume_notice_count": 2})
        self.h.deliver_pass = lambda: []
        os.environ["HUB_DELIVERD_AUTO"] = "0"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.root)

    def test_resume_notice_is_separate_and_original_untouched_once(self):
        original = "这是用户/session 的原文\n第二行保持不变"
        extra = {"source": "panel"}
        util.panel_secret(self.h.projects.ROOT); self.h._PANEL_OK = True  # 面板交过口令
        self.h.deliver("boss", original, sender="p1/cx", extra=extra)
        es = self.h.inbox_read("boss")
        self.assertEqual(len(es), 2, es)
        self.assertEqual(es[0]["text"], "暂停期间有 2 条消息给了用户，见面板‘给你的消息’")
        self.assertEqual(es[1]["text"], original)
        self.assertEqual(es[1]["from"], "p1/cx")
        self.assertEqual(es[1].get("source"), "panel")
        self.assertEqual(es[1].get("extra"), None)
        self.assertEqual(self.h._chief_meta_load_locked().get("resume_notice_count"), 0)
        self.h.deliver("boss", "第二条原文", sender="p1/cx")
        es2 = self.h.inbox_read("boss")
        self.assertEqual(len(es2), 3, es2)
        self.assertEqual(es2[2]["text"], "第二条原文")
        self.assertEqual(sum(1 for e in es2 if "暂停期间有" in e["text"]), 1)


class InboxRenameDedupTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_inbox_rename_dedupes_old_duplicate_ids_and_new_overlap(self):
        old_entries = [
            {"id": "a1", "from": "x", "to": "old", "ts": "1", "text": "旧1", "status": "queued"},
            {"id": "a1", "from": "x", "to": "old", "ts": "2", "text": "旧1重复", "status": "queued"},
            {"id": "a2", "from": "x", "to": "old", "ts": "3", "text": "旧2", "status": "delivered"},
            {"id": "a3", "from": "x", "to": "old", "ts": "4", "text": "旧3", "status": "queued"},
            {"id": "a3", "from": "x", "to": "old", "ts": "5", "text": "旧3重复", "status": "queued"},
        ]
        new_entries = [
            {"id": "a2", "from": "y", "to": "new", "ts": "0", "text": "新已有", "status": "queued"},
            {"id": "n1", "from": "y", "to": "new", "ts": "6", "text": "新自己的", "status": "queued"},
        ]
        self.h.inbox_write("old", old_entries)
        self.h.inbox_write("new", new_entries)
        self.h.inbox_rename("old", "new")
        es = self.h.inbox_read("new")
        ids = [e.get("id") for e in es]
        self.assertEqual(sorted(ids), ["a1", "a2", "a3", "n1"])
        self.assertEqual(len(ids), len(set(ids)))
        by = {e["id"]: e for e in es}
        self.assertEqual(by["a1"]["text"], "旧1")
        self.assertEqual(by["a2"]["text"], "新已有")
        self.assertEqual(by["a1"]["to"], "new")
        self.assertEqual(by["a3"]["text"], "旧3")
        self.assertFalse((self.h.INBOX / "old.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
