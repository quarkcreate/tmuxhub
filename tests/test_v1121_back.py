"""1.1.21 后端小毛病：
1 设置文件写坏：doctor 说明默认设置与恢复办法；保存时输出备份文件名（CLI 与面板接口）。
2 删除会话：清掉额度续跑记录和发给它的待发消息；先存档再清；发送人收到对方已删除的回告。
3 对账 settle_renames 拿到收件箱锁后再读登记表；消息日志读不出来按用过的名字处理。
4 hub 自建大总管也记录名字启用时间。
5 命令行工具已退出但屏幕残留确认框：不算待确认，允许/拒绝都拒掉并说明会话已退出。
"""
import contextlib
import io
import fcntl
import json
import os
import stat
import subprocess
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ConfigBrokenTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp")})
        (self.tmp / "backup").mkdir(parents=True, exist_ok=True)
        (self.tmp / "tmp").mkdir(parents=True, exist_ok=True)
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.bad = '{"approve_rules": {"deny_prefixes": ["rm"]},, }\n'

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_doctor_reports_broken_config_defaults_and_recovery(self):
        self.h.hubconfig.CONFIG.write_text(self.bad)
        findings = self.h.doctor_findings()
        msg = "\n".join(findings)
        self.assertIn("设置文件读不了", msg)
        self.assertIn("默认设置", msg)
        self.assertIn("恢复", msg)
        self.assertIn("config.json.bad-", msg)
        out = run(self.h, "doctor")
        for word in ("设置文件读不了", "默认设置", "恢复"):
            self.assertIn(word, out)
        # 正常设置不应误报
        self.h.hubconfig.CONFIG.unlink()
        self.h.hubconfig.save(self.h.hubconfig.load())
        self.assertFalse(any("设置文件读不了" in p for p in self.h.doctor_findings()))

    def test_config_get_warns_broken_file_but_keeps_json_output(self):
        self.h.hubconfig.CONFIG.write_text(self.bad)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.h.CMDS["config"](["get"])
        text = out.getvalue() + err.getvalue()
        self.assertIn("设置文件读不了", text)
        self.assertIn("默认设置", text)
        self.assertEqual(json.loads(out.getvalue())["backup_interval_min"], 5)

    def test_config_set_outputs_backup_name_and_panel_returns_it(self):
        self.h.hubconfig.CONFIG.write_text(self.bad)
        out = run(self.h, "config", "set", "backup_interval_min", "9")
        self.assertIn("9", out)
        self.assertIn("config.json.bad-", out)
        kept = list(self.h.hubconfig.ROOT.glob("config.json.bad-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), self.bad)
        self.assertEqual(stat.S_IMODE(kept[0].stat().st_mode), 0o600)
        self.assertIn(kept[0].name, out)
        self.assertEqual(self.h.hubconfig.load()["backup_interval_min"], 9)
        # 面板保存接口返回的是 hub config set 的输出，也要带备份文件名
        self.h.hubconfig.CONFIG.write_text(self.bad)
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        msg = ui.action({"act": "config_set", "key": "watchdog", "value": "false"})
        self.assertIn("config.json.bad-", msg)
        kept2 = list(self.h.hubconfig.ROOT.glob("config.json.bad-*"))
        self.assertGreaterEqual(len(kept2), 1)
        self.assertTrue(any(p.name in msg for p in kept2))


class RmCleanupTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "cx": {"kind": "codex", "cwd": str(self.tmp)},
            "w2": {"kind": "codex", "cwd": str(self.tmp)},
            "w3": {"kind": "codex", "cwd": str(self.tmp)}}})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _rm(self, name):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.h.cmd_rm([name])
        return out.getvalue()

    def _entry(self, eid, frm, to, text):
        return {"id": eid, "at": time.time(), "ts": self.h.NOW(), "from": frm,
                "project": "", "to": to, "text": text}

    def _outbox_write(self, entries, home=None):
        p = (home or self.h.HOME) / "state" / "outbox.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))

    def test_rm_archives_and_clears_quota_and_outbox_to_deleted(self):
        quota_raw = '{"quota": true, "resume_task": {"id": 7}}\n'
        (self.h.HOME / "state" / "cx.quota.json").write_text(quota_raw)
        (self.h.HOME / "state" / "cx.prefs.json").write_text('{"auto_resume": true}\n')
        gone = self._entry("a" * 12, "w3", "cx", "给 cx 的旧消息")
        keep = self._entry("b" * 12, "w3", "w2", "给 w2 的别动")
        self._outbox_write([gone, keep])
        out = self._rm("cx")
        self.assertNotIn("Traceback", out)
        # 额度续跑记录：先存档（0600）再清掉
        self.assertFalse((self.h.HOME / "state" / "cx.quota.json").exists())
        self.assertTrue((self.h.HOME / "state" / "cx.prefs.json").exists())
        qfiles = list((self.h.INBOX / "removed").glob("cx-*.quota.json"))
        self.assertEqual(len(qfiles), 1)
        self.assertEqual(qfiles[0].read_text(), quota_raw)
        self.assertEqual(stat.S_IMODE(qfiles[0].stat().st_mode), 0o600)
        # 待发箱：发给 cx 的已存档清除，别的会话的一条不动
        self.assertEqual(self.h._outbox_read(), [keep])
        ofiles = list((self.h.INBOX / "removed").glob("cx-*.outbox.jsonl"))
        self.assertEqual(len(ofiles), 1)
        archived = [json.loads(l) for l in ofiles[0].read_text().splitlines() if l.strip()]
        self.assertEqual([e["id"] for e in archived], ["a" * 12])
        self.assertEqual(archived[0]["text"], "给 cx 的旧消息")
        self.assertEqual(stat.S_IMODE(ofiles[0].stat().st_mode), 0o600)
        # 发送人查得到：因为对方已删除而没有送出
        w3 = self.h.inbox_read("w3")
        hits = [e for e in w3 if e.get("from") == "hub" and "没送出去" in e.get("text", "")]
        self.assertEqual(len(hits), 1)
        self.assertIn("对方已删除", hits[0]["text"])
        self.assertIn("给 cx 的旧消息", hits[0]["text"])
        # 保留的那条照常由投递器代发，不受影响
        self.assertEqual(self.h.outbox_tick(), 1)
        self.assertTrue(any(e.get("text") == "给 w2 的别动" for e in self.h.inbox_read("w2")))
        # 重建同名会话：收不到旧消息，也没有旧额度续跑记录
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.cmd_add(["cx", "codex", "--cwd", str(self.tmp)])
        self.assertEqual(self.h.inbox_read("cx"), [])
        self.assertFalse((self.h.HOME / "state" / "cx.quota.json").exists())
        self.assertEqual(self.h.outbox_tick(), 0)

    def test_rm_does_not_clear_when_archive_fails_first(self):
        (self.h.HOME / "state" / "cx.quota.json").write_text('{"quota": true}\n')
        keep = self._entry("c" * 12, "w3", "cx", "先别清")
        self._outbox_write([keep])
        (self.h.INBOX / "removed").write_text("挡路")  # 存档目录建不起来
        with self.assertRaises((OSError, SystemExit)):
            self._rm("cx")
        self.assertTrue((self.h.HOME / "state" / "cx.quota.json").exists())
        self.assertEqual([e["id"] for e in self.h._outbox_read()], ["c" * 12])
        self.assertIn("cx", self.h.reg()["agents"])

    def test_rm_cleans_other_projects_outbox_to_deleted_session(self):
        root, env = util.isolated_root()
        try:
            env = {k: v for k, v in env.items() if v is not None}
            env.update({"HUB_PROJECT": "p1", "HUB_BACKUP_DIR": str(root / "backup"),
                        "HUB_TMP_DIR": str(root / "tmp")})
            for k, v in env.items():
                os.environ[k] = str(v)
            for p in ("hq", "p1"):
                (root / "projects" / p / "inbox").mkdir(parents=True, exist_ok=True)
                (root / "projects" / p / "state").mkdir(parents=True, exist_ok=True)
            (root / "projects.json").write_text(json.dumps({"projects": {
                "hq": {"name": "hq", "title": "大总管", "dir": str(root / "projects" / "hq"),
                       "session": "hub-hq", "status": "active"},
                "p1": {"name": "p1", "title": "p1", "dir": str(root / "projects" / "p1"),
                       "session": "hub-p1", "status": "active"}}}))
            h = util.load_hub(env)
            h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
            with h.use_project("p1"):
                h.save(h.AGENTS, {"boss": "boss", "agents": {
                    "boss": {"kind": "claude", "cwd": str(root)},
                    "cx": {"kind": "codex", "cwd": str(root)},
                    "sendp": {"kind": "codex", "cwd": str(root)}}})
                self._outbox_write([self._entry("d" * 12, "sendp", "cx", "p1 待发给 cx")],
                                   home=root / "projects" / "p1")
            with h.use_project("hq"):
                h.save(h.AGENTS, {"boss": "boss", "agents": {
                    "boss": {"kind": "claude", "cwd": str(root)},
                    "sendq": {"kind": "codex", "cwd": str(root)}}})
                self._outbox_write([
                    dict(self._entry("e" * 12, "sendq", "cx", "hq 待发给 p1/cx"),
                         project="p1"),
                    dict(self._entry("f" * 12, "sendq", "boss", "hq 发给 p1/boss 的别动"),
                         project="p1")], home=root / "projects" / "hq")
            real, free = h._outbox_removed_other_projects, []

            def spy(*a):  # 清别的项目时自己的锁必须已放掉，否则两个项目同时删会互相等死
                with open(root / "projects" / "p1" / ".lock", "w") as f:
                    try:
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        free.append(True)
                    except OSError:
                        free.append(False)
                return real(*a)
            h._outbox_removed_other_projects = spy
            with h.use_project("p1"):
                with contextlib.redirect_stdout(io.StringIO()):
                    h.cmd_rm(["cx"])
                # p1 自己的待发箱：发给 cx 的清掉
                self.assertEqual(h._outbox_read(), [])
                p1_removed = root / "projects" / "p1" / "inbox" / "removed"
                archived = []
                for f in p1_removed.glob("cx-*.outbox.jsonl"):
                    archived += [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
                self.assertEqual({e["id"] for e in archived}, {"d" * 12, "e" * 12})
                hits = [e for e in h.inbox_read("sendp") if "没送出去" in e.get("text", "")]
                self.assertTrue(hits and all("对方已删除" in e["text"] for e in hits))
            self.assertEqual(free, [True])
            with h.use_project("hq"):
                # hq 的待发箱：只清掉发给 p1/cx 的那条，别的项目和别的会话不动
                left = h._outbox_read()
                self.assertEqual([e["id"] for e in left], ["f" * 12])
                self.assertEqual(left[0]["project"], "p1")
                hits = [e for e in h.inbox_read("sendq") if "没送出去" in e.get("text", "")]
                self.assertEqual(len(hits), 1)
                self.assertIn("p1/cx", hits[0]["text"])
                self.assertIn("对方已删除", hits[0]["text"])
        finally:
            util.safe_rmtree(root)


class RenameRaceTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_settle_renames_rereads_registry_inside_inbox_lock(self):
        self.h.save(self.h.AGENTS, {"boss": "boss", "renamed": {"old": "new"}, "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "new": {"kind": "codex", "cwd": str(self.tmp)}}})
        self.h.inbox_write("old", [{"id": "q1", "from": "boss", "to": "old", "ts": "t",
                                    "text": "给改名前旧名字的", "status": "queued"}])
        real_lock = self.h.inbox_locked

        @contextlib.contextmanager
        def race_on_lock():
            # 拿到收件箱锁时登记表已经变了：old 又被新会话占用，new 已经不在了
            r = self.h.reg()
            r["agents"].pop("new", None)
            r["agents"]["old"] = {"kind": "codex", "cwd": str(self.tmp)}
            self.h.save(self.h.AGENTS, r)
            with real_lock():
                yield

        self.h.inbox_locked = race_on_lock
        self.h.settle_renames()
        self.assertEqual([e["text"] for e in self.h.inbox_read("old")], ["给改名前旧名字的"])
        self.assertEqual(self.h.inbox_read("new"), [])
        self.assertFalse((self.h.INBOX / "new.jsonl").exists())
        r = self.h.reg()
        self.assertIn("old", r["agents"])
        self.assertNotIn("new", r["agents"])
        self.assertNotIn("old", r.get("renamed") or {})

    def test_mark_name_since_unreadable_log_treats_name_as_used(self):
        self.h.LOG.mkdir(parents=True, exist_ok=True)
        (self.h.LOG / "messages.log").mkdir()  # 读日志会抛 OSError
        with contextlib.redirect_stdout(io.StringIO()):
            self.h.cmd_add(["fresh", "codex", "--cwd", str(self.tmp)])
        r = self.h.reg()
        self.assertIn("fresh", r.get("name_since") or {})

    def test_mark_name_since_unused_name_in_readable_log_stays_clean(self):
        self.h.LOG.mkdir(parents=True, exist_ok=True)
        (self.h.LOG / "messages.log").write_text("[2026-01-01 00:00:00] boss -> other: hi\n")
        r = {"name_since": {}}
        self.h.mark_name_since(r, "fresh")
        self.assertNotIn("fresh", r["name_since"])


class EnsureHqNameSinceTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.root, env = util.isolated_root()
        self.env = {k: v for k, v in env.items() if v is not None}
        self.env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                         "HUB_TMP_DIR": str(self.root / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)  # 去掉并行 runner 留下的 HUB_HOME 等，按多项目默认 hq 启动
            else:
                os.environ[k] = str(v)
        for k, v in self.env.items():
            os.environ[k] = str(v)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.root)

    def test_ensure_hq_marks_boss_name_since_like_add(self):
        log = self.root / "projects" / "hq" / "log"
        log.mkdir(parents=True, exist_ok=True)
        (log / "messages.log").write_text("[2026-01-01 00:00:00] someone -> boss: 旧消息\n")
        h = util.load_hub(self.env)
        h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        h.ensure_hq()
        with h.use_project("hq"):
            r = h.reg()
        self.assertIn("boss", r["agents"])
        self.assertEqual(r.get("boss"), "boss")
        self.assertIn("boss", r.get("name_since") or {})

    def test_ensure_hq_no_old_boss_log_leaves_name_since_clean(self):
        h = util.load_hub(self.env)
        h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        h.ensure_hq()
        with h.use_project("hq"):
            r = h.reg()
        self.assertIn("boss", r["agents"])
        self.assertNotIn("boss", r.get("name_since") or {})


class ExitedAskHubTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "w": {"kind": "claude", "cwd": str(self.tmp)}}})
        self.dialog = ("─" * 40 + "\n"
                       f" Bash command\n  cat {self.tmp}/ok.txt\n\n"
                       " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n esc to cancel\n")
        self.h._capture = lambda n, h=0: self.dialog
        self.sends = []
        self.h.tmux = lambda *a, **k: self.sends.append(a) or subprocess.CompletedProcess(a, 1, "", "")
        self.h.pane_pids = lambda: {"w": 123}
        self.h.cli_running = lambda n, p=None: False

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_ask_info_exited_returns_none(self):
        info = json.loads(run(self.h, "ask-info", "w"))
        self.assertEqual(info["action"], "none")
        self.assertIn("退出", info["reason"])

    def test_approve_and_deny_exited_refuse_without_sending_keys(self):
        with self.assertRaises(SystemExit) as c:
            run(self.h, "approve", "w", "--force")
        self.assertIn("退出", str(c.exception))
        with self.assertRaises(SystemExit) as c:
            run(self.h, "deny", "w", "危险")
        self.assertIn("退出", str(c.exception))
        self.assertFalse(any("Enter" in a or "Escape" in a for a in self.sends), self.sends)

    def test_running_session_still_allow(self):
        self.h.cli_running = lambda n, p=None: True
        info = json.loads(run(self.h, "ask-info", "w"))
        self.assertEqual(info["action"], "allow")


class ExitedAskUiTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"),
                    "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.home = self.tmp
        (self.home / "state").mkdir(parents=True, exist_ok=True)
        (self.home / "agents.json").write_text(json.dumps({
            "boss": "boss", "agents": {"boss": {"kind": "claude", "cwd": str(self.tmp)},
                                       "w": {"kind": "claude", "cwd": str(self.tmp)}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.dialog = ("─" * 40 + "\n"
                       f" Bash command\n  cat {self.tmp}/ok.txt\n\n"
                       " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n esc to cancel\n")
        self.sends = []
        self.ui.screen = lambda n, h=0: self.dialog
        self.ui.sh = lambda *a, **k: json.dumps({"action": "allow", "reason": "路径在允许范围"})
        self.ui.pane_pids = lambda: {"w": 123}
        self.ui.cli_running = lambda n, p=None: False
        self.ui.tmux = lambda *a, **k: self.sends.append(a)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_pending_list_skips_exited_session(self):
        self.assertEqual(self.ui.pending_items(), [])

    def test_panel_approve_and_deny_exited_refuse(self):
        msg = self.ui._panel_approve("w", seen=self.dialog)
        self.assertIn("退出", msg)
        self.assertNotIn("已代为确认", msg)
        msg2 = self.ui.action({"act": "deny", "name": "w"})
        self.assertIn("退出", msg2)
        self.assertNotIn("已拒绝", msg2)
        self.assertEqual(self.sends, [])


if __name__ == "__main__":
    unittest.main()
