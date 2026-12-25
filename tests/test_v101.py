import json
import os
import time
import unittest
from pathlib import Path

import util


class EnsureHqTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_existing_opus_boss_is_not_duplicated(self):
        with self.h.use_project("hq"):
            r = self.h.reg()
            r["agents"].pop("boss", None)
            r["agents"]["opus"] = {"kind": "claude", "provider": "claude",
                                   "model": "opus", "cwd": str(self.root), "role": "大总管"}
            r["boss"] = "opus"
            self.h.save(self.h.AGENTS, r)
        self.h.ensure_hq()
        with self.h.use_project("hq"):
            r = self.h.reg()
        self.assertEqual(list(r["agents"]), ["opus"])
        self.assertEqual(r["boss"], "opus")


if __name__ == "__main__":
    unittest.main()


class ExternalDiskTest(unittest.TestCase):
    def test_unwritable_tmp_and_backup_fallback(self):
        tmp, env = util.isolated_env()
        ro = Path(tmp) / "readonly"
        ro.mkdir()
        ro.chmod(0o500)
        try:
            for k, v in env.items():
                os.environ[k] = str(v)
            cfg = util.load_module(util.ROOT / "hubconfig.py")
            c = cfg.load()
            c["tmp_dir"] = str(ro)
            c["backup_dir"] = str(ro)
            cfg.save(c)
            self.assertNotEqual(cfg.tmp_dir(), str(ro))
            self.assertFalse(cfg.backup_root()[1])
            self.assertIn("完全磁盘访问", cfg.storage_warning())
            h = util.load_hub(env)
            self.assertIn("完全磁盘访问", " ".join(h.doctor_findings()))
        finally:
            ro.chmod(0o700)
            util.safe_rmtree(tmp)


class SilenceReminderTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        os.environ["HUB_WATCHDOG"] = "1"
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg()
                r["agents"]["boss"].pop("stopped", None)
                r["agents"]["boss"].pop("default_paused", None)
                self.h.save(self.h.AGENTS, r)
        self.h.pane_pids = lambda: {"boss": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.cmd_up = lambda args: None
        self.h.inbox = {}
        self.h.deliver = lambda to, msg, sender=None: self.h.inbox_append(
            to, sender or self.h.current_sender(), msg)
        self.h.hubconfig.save(dict(self.h.hubconfig.load(), watchdog=True,
                                   report_silence_min=1, watchdog_interval_min=1))

    def tearDown(self):
        util.safe_rmtree(self.root)

    def project(self, name, task_status=None):
        self.h.CMDS["project"](["new", name])
        if task_status:
            with self.h.use_project(name):
                self.h.save(self.h.TASKS, {"next": 2, "items": [
                    {"id": 1, "title": "T", "owner": "boss", "status": task_status, "notes": []}]})

    def texts(self):
        return "\n".join(e["text"] for e in self.h.inbox_read("boss"))

    def test_done_without_acceptance_counts_as_unfinished(self):
        self.project("done1", "完成")
        self.project("done2", "完成")
        with self.h.use_project("done2"):
            self.h.save(self.h.TASKS, {"next": 2, "items": [
                {"id": 1, "title": "T", "owner": "boss", "status": "完成",
                 "notes": ["2026-12-15 boss: 验收通过"]}]})
        now = time.time()
        self.h._watchdog_tick(now=now)
        self.h._watchdog_tick(now=now + 120)
        t = self.texts()
        self.assertIn("done1", t)
        self.assertNotIn("done2", t)

    def test_idle_project_never_reminded_and_active_once_combined(self):
        self.project("idle")
        self.project("act1", "进行中")
        self.project("act2", "待办")
        now = time.time()
        self.h._watchdog_tick(now=now)
        self.h._watchdog_tick(now=now + 24 * 3600)
        t = self.texts()
        self.assertNotIn("idle", t)
        self.assertIn("act1", t)
        self.assertIn("act2", t)
        self.assertEqual(t.count("没有汇报"), 1)  # 同类提醒合并成一条
        n = len(self.h.inbox_read("boss"))
        self.h._watchdog_tick(now=now + 24 * 3600 + 600)
        self.assertEqual(len(self.h.inbox_read("boss")), n)  # 同一轮沉默不重复


class PanelHotfixTest(unittest.TestCase):
    def test_suggestion_ignores_confirm_yes_and_esc(self):
        tmp, env = util.isolated_env()
        try:
            ui = util.load_module(util.ROOT / "ui.py", env)
            def fake_tmux(*a, **k):
                return type("R", (), {"returncode": 0, "stdout":
                    "❯ \x1b[2m1. Yes\x1b[0m\n────\n" })()
            ui.tmux = fake_tmux
            self.assertEqual(ui.suggestion("x"), "")
            ui.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout":
                "❯ \x1b[2m继续处理任务\x1b[0m\n────\n"})()
            self.assertEqual(ui.suggestion("x"), "继续处理任务")
            ui.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout":
                "❯ \x1b[2m继续处理任务\x1b[0m\n────\nESC TO CANCEL\n"})()
            self.assertEqual(ui.suggestion("x"), "")
        finally:
            util.safe_rmtree(tmp)

    def test_agent_selected_blue_and_boss_first_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn(".agent.sel", html)
        self.assertIn("var(--accent) 24%", html)
        self.assertIn("sortAgents(S.agents || [])", html)   # 1.1.17 删掉死代码 drawAgents 后由标签条 drawTabs 使用
        self.assertIn("function sortAgents", html)

    def test_warning_width_and_root_fallback_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn("max-width: 26vw", html)
        hub = (util.ROOT / "hub").read_text()
        self.assertIn("env_pairs(projects.ROOT)", hub)

    def test_switch_timeout_text_and_ignore_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn("切换后会话仍在忙，没看到测试消息，不影响使用", html)
        self.assertIn('data-act="ignore_switch"', html)
        self.assertIn('opts.get("ignore")', (util.ROOT / "hub").read_text())

    def test_keyboard_empty_box_and_hq_boss_name_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn('tag === "INPUT" || tag === "TEXTAREA"', html)
        self.assertIn('editingText = ae.value || ""', html)
        self.assertIn("canForwardAskKey(tag", html)
        self.assertIn("}, true);", html)
        self.assertIn("function hqBossName()", html)
        self.assertIn("find(x => x.boss)", html)
        self.assertIn("name: hqBossName()", html)


class BackupGuardTest(unittest.TestCase):
    def test_registered_project_repos_excluded_unregistered_new_is_leak(self):
        tmp, env = util.isolated_env()
        backup = Path(tmp) / "backup"
        backup.mkdir()
        (Path(tmp) / "projects.json").write_text(json.dumps(
            {"projects": {"main": {}, "hq": {}, "demo2": {}}}))
        for name in ("main.git", "hq.git", "demo2.git", "legacy-proto.git", "agenthub.git", "zz.git"):
            (backup / name).mkdir()
            (backup / name / "x").write_text(name)
        try:
            snap = util.load_module(util.ROOT / "tests" / "snapshot_dir.py")
            ex = snap.backup_excludes(tmp)
            for name in ("main.git", "hq.git", "demo2.git", "legacy-proto.git", "agenthub.git"):
                self.assertIn(name, ex)
            before = snap.snapshot(str(backup), ex)
            (backup / "main.git" / "new").write_text("ok")
            self.assertEqual(before, snap.snapshot(str(backup), ex))
            (backup / "zz.git" / "new").write_text("leak")
            self.assertNotEqual(before, snap.snapshot(str(backup), ex))
        finally:
            util.safe_rmtree(tmp)


class TmuxIsolationTest(unittest.TestCase):
    def test_isolated_root_has_private_socket(self):
        root, env = util.isolated_root()
        try:
            self.assertTrue(env["HUB_TMUX_SOCKET"])
            self.assertNotIn(env["HUB_TMUX_SOCKET"], ("", "hub", "default"))
        finally:
            util.safe_rmtree(root)


class SurveySkipTest(unittest.TestCase):
    AGY = "How's the CLI experience so far?\n[1] Good  [2] Fine  [3] Bad  [0] Skip\n"
    CLAUDE = "How is Claude doing this session?\n1: Great  2: Good  0: Dismiss\n"

    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.CMDS["add"](["a", "claude", "--model", "x", "--cwd", str(self.tmp)])
        self.h.inbox_append("a", "boss", "hello")
        self.sent = []
        self.screen = {"text": self.AGY}
        self.h.pane_pids = lambda: {"a": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h._capture = lambda n, history=0: self.screen["text"]
        self.h.tmux = lambda *a, **k: self.sent.append(a) or type("R", (), {"returncode": 0, "stdout": ""})()

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_agy_and_claude_detection(self):
        self.assertEqual(self.h.survey_kind(self.AGY), "agy")
        self.assertEqual(self.h.survey_kind(self.CLAUDE), "claude")
        self.assertEqual(self.h.survey_kind(self.AGY + "Do you want to proceed?\n❯ 1. Yes"), "")

    def test_survey_skipped_once_then_delivery_continues(self):
        self.h.deliver_pass(confirm_sec=0)
        self.assertEqual(sum(1 for a in self.sent if a[-1] == "0"), 1)
        first = len(self.sent)
        self.h.deliver_pass(confirm_sec=0)  # 同一问卷不再按键
        self.assertEqual(sum(1 for a in self.sent[first:] if a[-1] == "0"), 0)
        self.screen["text"] = "普通输出\n❯ "
        self.h.deliver_pass(confirm_sec=0)
        self.assertTrue(any(a[0] == "paste-buffer" for a in self.sent), self.sent)

    def test_permission_box_coexists_no_survey_key(self):
        self.screen["text"] = self.AGY + "Do you want to proceed?\n❯ 1. Yes\n  2. No"
        self.h.detect_status = lambda n, a, p=None: ("ask", "", "")
        self.h.deliver_pass(confirm_sec=0)
        self.assertFalse(any(a[-1] == "0" for a in self.sent))
        self.assertFalse(any(a[0] == "paste-buffer" for a in self.sent))


class StopStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.CMDS["add"](["a", "claude", "--model", "x", "--cwd", str(self.tmp)])
        self.h.ensure_session = lambda: None
        self.h.ensure_deliverd = lambda: False
        self.h.pane_pids = lambda: {}
        self.h.cli_running = lambda n, p=None: False
        self.h._sid_in_use = lambda sid: False
        self.h.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
        self.launched = []
        self.h.launch = lambda name, a: self.launched.append(name)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def run_hub(self, *argv):
        import contextlib
        import io
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            self.h.CMDS[argv[0]](list(argv[1:]))
        return b.getvalue()

    def test_manual_stop_not_autostarted(self):
        self.run_hub("stop", "a")
        self.assertTrue(self.h.reg()["agents"]["a"]["stopped"])
        self.run_hub("up")
        self.assertEqual(self.launched, [])
        self.run_hub("up", "a")
        self.assertEqual(self.launched, [])
        self.run_hub("up", "a", "--force")
        self.assertEqual(self.launched, ["a"])
        self.assertFalse(self.h.reg()["agents"]["a"].get("stopped"))

    def test_resume_sid_in_use_skips(self):
        self.h._sid_in_use = lambda sid: True
        out = self.run_hub("up", "a")
        self.assertIn("占用", out)
        self.assertEqual(self.launched, [])

    def test_explicit_up_stopped_hints_force(self):
        self.run_hub("stop", "a")
        out = self.run_hub("up", "a")
        self.assertIn("--force", out)

    def test_ui_uses_stop_and_force_recover(self):
        src = (util.ROOT / "ui.py").read_text()
        self.assertIn('sh(HUB, "stop", n', src)
        self.assertIn('[n, "--force"]', src)


class Findings82Test(unittest.TestCase):
    def test_task_show_brief(self):
        tmp, env = util.isolated_env()
        try:
            h = util.load_hub(env)
            import contextlib
            import io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                h.CMDS["task"](["add", "简短任务"])
            self.assertIn("已建", buf.getvalue())
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                h.CMDS["task"](["show", "1", "--brief"])
            brief = buf.getvalue()
            self.assertIn("#1", brief)
            self.assertIn("待办", brief)
            self.assertIn("简短任务", brief)
            self.assertNotIn('"notes"', brief)
        finally:
            util.safe_rmtree(tmp)

    def test_boss_hubmd_points_to_code_dir(self):
        tmp, env = util.isolated_env()
        try:
            h = util.load_hub(env)
            h.CMDS["add"](["a", "claude", "--cwd", str(tmp)])
            got = []
            h.deliver = lambda to, msg, sender=None: got.append((to, msg))
            h.CMDS["boss"](["a"])
            self.assertTrue(any(str(util.ROOT / "HUB.md") in m for _, m in got))
        finally:
            util.safe_rmtree(tmp)

    def test_hints_and_nowrap_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn("输入框为空时也可用键盘", html)
        self.assertIn("text-overflow: ellipsis", html)
        self.assertIn("white-space: nowrap", html)
        self.assertIn("aname", html)
        ui = (util.ROOT / "ui.py").read_text()
        self.assertIn('re.search(r"esc to cancel", l, re.I)', ui)


class BackupFailureTest(unittest.TestCase):
    def test_non_fast_forward_does_not_mark_success(self):
        import subprocess
        root, env = util.isolated_root()
        try:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
            h = util.load_module(util.ROOT / "hub", env)
            h.ensure_hq()
            backup = Path(root) / "backup"; backup.mkdir()
            cfg = h.hubconfig.load(); cfg["backup_dir"] = str(backup); cfg["backup_interval_min"] = 1
            h.hubconfig.save(cfg)
            with h.use_project("hq"):
                (h.HOME / "data.txt").write_text("local")
                # 造一个不相关历史的裸库
                bare = backup / "hq.git"
                subprocess.run(["git", "-C", str(h.HOME), "-c", "user.name=x", "-c", "user.email=x@y",
                                "init", "-q"], check=True)
                subprocess.run(["git", "-C", str(h.HOME), "symbolic-ref", "HEAD", "refs/heads/master"],
                               check=True)
                subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
                seed = Path(root) / "seed"; seed.mkdir()
                subprocess.run(["git", "-C", str(seed), "-c", "user.name=x", "-c", "user.email=x@y",
                                "init", "-q"], check=True)
                (seed / "old.txt").write_text("old")
                subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(seed), "-c", "user.name=x", "-c", "user.email=x@y",
                                "commit", "-q", "-m", "old"], check=True)
                subprocess.run(["git", "-C", str(seed), "remote", "add", "b", str(bare)], check=True)
                subprocess.run(["git", "-C", str(seed), "push", "-q", "b", "HEAD:master"], check=True)
                h._backup_if_due()
                self.assertFalse((h.HOME / ".last_backup").exists())
                f = h.backup_failure()
                self.assertTrue(f and f.get("reason"))
                self.assertIn("旧历史", f["reason"])
                self.assertIn("改名或移走", f["reason"])
                self.assertNotIn("non-fast-forward", f["reason"])
                spy = h._backup_state_path(); d = json.loads(spy.read_text())
                d["since"] = time.time() - 10000; spy.write_text(json.dumps(d))
                self.assertTrue(h.backup_failure()["overdue"])
                # 修复：保留旧库改名，新库重推
                bare.rename(backup / "hq-before-fix.git")
                subprocess.run(["git", "-C", str(h.HOME), "-c", "user.name=x", "-c", "user.email=x@y",
                                "init", "-q"], check=True)
                subprocess.run(["git", "-C", str(h.HOME), "symbolic-ref", "HEAD", "refs/heads/master"],
                               check=True)
                subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
                (h.HOME / "data2.txt").write_text("new")
                h._backup_if_due()
                self.assertTrue((h.HOME / ".last_backup").exists())
                self.assertIsNone(h.backup_failure())
        finally:
            util.safe_rmtree(root)


class DeliveredReadTest(unittest.TestCase):
    def test_delivered_message_is_marked_read(self):
        tmp, env = util.isolated_env()
        try:
            h = util.load_hub(env)
            h.CMDS["add"](["a", "claude", "--cwd", str(tmp)])
            e = h.inbox_append("a", "boss", "hello")
            h.pane_pids = lambda: {"a": 1}
            h.cli_running = lambda n, p=None: True
            h.detect_status = lambda n, a, p=None: ("idle", "", "")
            h._capture = lambda n, history=0: "#" + e["id"][:6]
            h.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
            h.deliver_pass(confirm_sec=0)
            h.deliver_pass(confirm_sec=0)
            got = h.inbox_read("a")[0]
            self.assertEqual(got["status"], "delivered")
            self.assertTrue(got["read"])
        finally:
            util.safe_rmtree(tmp)


class BackgroundRootTest(unittest.TestCase):
    def test_background_commands_carry_agent_hub_root(self):
        root, env = util.isolated_root()
        try:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
            h = util.load_module(util.ROOT / "hub", env)
            prefix = h._project_env_prefix()
            self.assertIn(f"AGENTHUB_ROOT={root}", prefix)
            self.assertIn(f"AGENTHUB_ROOT={root}", h._deliverd_cmd())
            self.assertIn(f"AGENTHUB_ROOT={root}", h._saver_cmd())
        finally:
            util.safe_rmtree(root)


class QuotaResetTest(unittest.TestCase):
    def test_reset_reached_allows_one_attempt_then_blocks(self):
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = str(v)
            q = util.load_module(util.ROOT / "hubquota.py")
            state = Path(tmp) / "state"
            t0 = 100000.0
            screen = "⚠ Individual quota reached. Resets in 4h\n❯ "
            self.assertTrue(q.quota_status("agy", screen, state, "a", now=t0)["quota"])
            self.assertTrue(q.quota_status("agy", screen, state, "a", now=t0 + 3 * 3600)["quota"])
            r = q.quota_status("agy", screen, state, "a", now=t0 + 4 * 3600 + 1)
            self.assertFalse(r["quota"]); self.assertTrue(r["recovering"])
            q.mark_quota_attempt(state, "a")
            self.assertTrue(q.quota_status("agy", screen, state, "a", now=t0 + 4 * 3600 + 2)["quota"])
        finally:
            util.safe_rmtree(tmp)

    def test_no_reset_old_error_above_prompt(self):
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = str(v)
            q = util.load_module(util.ROOT / "hubquota.py")
            state = Path(tmp) / "state"
            screen = "old Individual quota reached\n普通输出\n❯ "
            self.assertTrue(q.quota_status("agy", screen, state, "a", now=1000)["quota"])
            self.assertFalse(q.quota_status("agy", screen, state, "a", now=1000 + 601)["quota"])
            no_prompt = "old Individual quota reached\n普通输出"
            self.assertTrue(q.quota_status("agy", no_prompt, state, "b", now=1000)["quota"])
            self.assertTrue(q.quota_status("agy", no_prompt, state, "b", now=1000 + 601)["quota"])
        finally:
            util.safe_rmtree(tmp)


class QuotaFingerprintTest(unittest.TestCase):
    """第 23 条补：底栏数字变化不算新报错；Claude 周额度提示能识别；试投后隔 30 分钟再试。"""

    def setUp(self):
        import tempfile
        self.q = util.load_module(util.ROOT / "hubquota.py")
        self.state = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))

    def tearDown(self):
        util.safe_rmtree(self.state)

    def agy(self, n):
        return ("● Ran tests\n⚠ Individual quota reached. Please upgrade your subscription to increase your\n"
                "limits. Resets in 2h0m0s.\nError ID: 61ed9741-954\n────\n>\n────\n"
                f"? for shortcuts      auto · Gemini · medium\n  Ollama $60.00/$60 | 7d {n}req")

    def test_changing_footer_does_not_push_reset_later(self):
        t0 = 1_000_000
        for i in range(0, 7200, 60):
            self.assertTrue(self.q.quota_status("agy", self.agy(i), self.state, "g", now=t0 + i)["quota"])
        self.assertFalse(self.q.quota_status("agy", self.agy(9999), self.state, "g", now=t0 + 7201)["quota"])

    def test_new_error_id_restarts_timer(self):
        t0 = 1_000_000
        self.q.quota_status("agy", self.agy(1), self.state, "g", now=t0)
        newer = self.agy(1).replace("61ed9741-954", "61ed9741-1016")
        self.assertTrue(self.q.quota_status("agy", newer, self.state, "g", now=t0 + 7201)["quota"])

    def test_claude_weekly_limit_detected_and_retry_spacing(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        t0 = datetime(2026, 12, 17, 11, 0, tzinfo=ZoneInfo("America/Los_Angeles")).timestamp()
        scr = lambda n: ("  ⎿  You've hit your weekly limit · resets Dec 17 at 12pm (America/Los_Angeles)\n"
                         f"     /upgrade or /usage-credits to finish\n❯ \n  Ollama $60/$60 | 7d {n}req")
        self.assertTrue(self.q.quota("claude", scr(1)))
        self.assertFalse(self.q.quota("claude", "我们在讨论 you've hit your weekly limit 这句话"))
        for i in range(0, 600, 60):
            self.assertTrue(self.q.quota_status("claude", scr(i), self.state, "p", now=t0 + i)["quota"])
        self.assertFalse(self.q.quota_status("claude", scr(700), self.state, "p", now=t0 + 3601)["quota"])
        self.q.mark_quota_attempt(self.state, "p", now=t0 + 3602)
        self.assertTrue(self.q.quota_status("claude", scr(800), self.state, "p", now=t0 + 3602 + 1799)["quota"])
        self.assertFalse(self.q.quota_status("claude", scr(900), self.state, "p", now=t0 + 3602 + 1801)["quota"])


class PendingItemsTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        self.h.CMDS["project"](["new", "p1"])
        self.h.CMDS["project"](["new", "p2"])
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.pane_pids = lambda: {"boss": 1}  # 模拟会话进程在跑
        self.ui.cli_running = lambda n, p=None: True
        self.ui.screen = lambda n, h=0, fresh=False: "Do you want to proceed?\n❯ 1. Yes\n  2. No"
        self.ui.sh = lambda *a, **k: json.dumps({"action": "allow", "reason": "路径在允许范围"})

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_pending_items_across_projects(self):
        items = self.ui.pending_items()
        self.assertEqual({x["project"] for x in items}, {"hq", "p1", "p2"})
        self.assertTrue(all(x["risk"] == "low" for x in items))

    def test_auto_low_risk_approves_and_logs(self):
        cfg = self.ui.hubconfig.load(); cfg["auto_approve_low_risk"] = True
        self.ui.hubconfig.save(cfg)
        calls = []
        self.ui._panel_approve = lambda n, **k: calls.append(n) or self.ui.hubstate.Msg(f"已代为确认 {n}", "approved")
        self.assertEqual(self.ui.pending_items(), [])
        self.assertEqual(sorted(calls), ["boss", "boss", "boss"])  # hq + 两个项目

    def test_home_pending_source(self):
        html = (util.ROOT / "ui.html").read_text()
        for token in ("pendingBox", "pendingAct", "riskLabel", "auto_approve_low_risk"):
            self.assertIn(token, html)


class Finding30Test(unittest.TestCase):
    def test_claude_absolute_weekly_reset_and_ascii_prompt(self):
        from datetime import datetime
        try:
            from zoneinfo import ZoneInfo
        except ImportError:
            self.skipTest("zoneinfo unavailable")
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = str(v)
            q = util.load_module(util.ROOT / "hubquota.py")
            state = Path(tmp) / "state"
            tz = ZoneInfo("America/Los_Angeles")
            now = datetime(2026, 12, 17, 11, 0, tzinfo=tz).timestamp()
            text = "We've hit your weekly limit · resets Dec 17 at 12pm (America/Los_Angeles)"
            self.assertTrue(q.quota_status("claude", text, state, "c", now=now)["quota"])
            self.assertFalse(q.quota_status("claude", text, state, "c", now=now + 3601)["quota"])
            ascii_screen = ("⚠ Individual quota reached. Please upgrade your subscription to increase your\n"
                            "limits.\nError ID: 61ed9741-954\n────\n>\n────\n? for shortcuts  auto · Gemini · medium")
            self.assertTrue(q.quota_status("agy", ascii_screen, state, "a", now=100000)["quota"])
            self.assertFalse(q.quota_status("agy", ascii_screen, state, "a", now=100601)["quota"])
        finally:
            util.safe_rmtree(tmp)

    def test_user_message_bypasses_quota_and_watchdog_dedupe(self):
        tmp, env = util.isolated_env()
        try:
            h = util.load_hub(env)
            h.CMDS["add"](["a", "claude", "--cwd", str(tmp)])
            util.panel_secret(tmp)
            e = h.inbox_append("a", "我", "用户消息", extra=util.FROM_PANEL)
            h.pane_pids = lambda: {"a": 1}
            h.cli_running = lambda n, p=None: True
            h.detect_status = lambda n, a, p=None: ("quota", "", "")
            h._capture = lambda n, history=0: "#" + e["id"][:6]
            sent = []
            h.tmux = lambda *a, **k: sent.append(a) or type("R", (), {"returncode": 0, "stdout": ""})()
            h.deliver_pass(confirm_sec=0)
            self.assertTrue(any(a[0] == "paste-buffer" for a in sent), sent)
            h.inbox_append("a", "看门狗", "额度用完提醒")
            h.inbox_append("a", "看门狗", "额度用完提醒")
            self.assertEqual(sum(1 for x in h.inbox_read("a") if x.get("from") == "看门狗"), 1)
        finally:
            util.safe_rmtree(tmp)
