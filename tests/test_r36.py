import contextlib
import io
import json
import os
import shutil
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ReconcileTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--model", "x")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_multiline_not_duplicated(self):
        ts = "2026-12-14 10:00:00"
        self.h.inbox_append("a", "x", "第一行\n第二行")
        es = self.h.inbox_read("a")
        es[-1]["ts"] = ts
        self.h.inbox_write("a", es)
        self.h.LOG.mkdir(parents=True, exist_ok=True)
        (self.h.LOG / "messages.log").write_text(f"[{ts}] x -> a: 第一行 ⏎ 第二行\n")
        self.assertEqual(self.h.reconcile_current(), 0)
        self.assertEqual(len(self.h.inbox_read("a")), 1)

    def test_missing_multiline_restored_with_newlines(self):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.h.LOG.mkdir(parents=True, exist_ok=True)
        (self.h.LOG / "messages.log").write_text(f"[{ts}] x -> a: 甲 ⏎ 乙\n")
        self.assertEqual(self.h.reconcile_current(), 1)
        es = self.h.inbox_read("a")
        self.assertEqual(len(es), 1)
        self.assertEqual(es[0]["text"], "甲\n乙")


class SwitchProbeTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--model", "x")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def _set_check(self):
        with self.h.locked():
            r = self.h.reg(); a = r["agents"]["a"]
            a["switch_check"] = {"probe_id": "abcdef123456", "since": time.time(), "old_sid": "old"}
            self.h.save(self.h.AGENTS, r)

    def test_timeout_is_unconfirmed_not_success(self):
        self._set_check()
        sid = self.h.reg()["agents"]["a"]["session_id"]
        self.h._capture = lambda n, hist=0: "没有探测消息"
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"], now=time.time() + 9999)
        self.assertEqual(res, "timeout")
        a = self.h.reg()["agents"]["a"]
        self.assertTrue(a["switch_unconfirmed"])
        self.assertEqual(a["session_id"], sid)
        self.assertEqual(a["model_history"][-1]["mode"], "probe_timeout")
        self.assertNotIn("switch_check", a)

    def test_non_signature_api_error_is_suspect_and_keeps_session(self):
        self._set_check()
        sid = self.h.reg()["agents"]["a"]["session_id"]
        self.h._capture = lambda n, hist=0: "[来自 系统] 探测 #abcdef\nAPI Error: 401 unauthorized"
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"])
        self.assertEqual(res, "suspect")
        a = self.h.reg()["agents"]["a"]
        self.assertEqual(a["session_id"], sid)  # 不自动丢会话
        self.assertIn("401", a["switch_suspect"])
        self.assertEqual(a["model_history"][-1]["mode"], "probe_suspect")

    def test_history_api_error_after_old_marker_ignored(self):
        self._set_check()
        self.h._capture = lambda n, hist=0: (
            "[hub] 启动标记 a\nAPI Error: 401 old\n[来自 系统] 探测 #abcdef\nok")
        # 探测短码之后只有 ok；历史 401 在标记后但探测前，不在 tail
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"])
        self.assertEqual(res, "checking")


class ApproveRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "w", "claude", "--model", "x", "--cwd", str(self.tmp))
        self.sends = []
        self.h.tmux = lambda *a, **k: self.sends.append(a)
        self.h.pane_pids = lambda: {"w": 1}  # 模拟会话进程在跑
        self.h.cli_running = lambda n, p=None: True

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_only_pure_yes_selected(self):
        # 按了下键光标才移动；没移到位就不许回车
        self.h._capture = lambda n, hist=0: (
            "Do you want to proceed?\n  1. Yes, and don't ask again\n❯ 2. Yes\n" if any("Down" in a for a in self.sends)
            else "Do you want to proceed?\n❯ 1. Yes, and don't ask again\n  2. Yes\n")
        run(self.h, "approve", "w", "--force")
        self.assertTrue(any("Down" in a for a in self.sends))
        self.assertTrue(any("Enter" in a for a in self.sends))

    def test_wide_only_yes_refused(self):
        self.h._capture = lambda n, hist=0: (
            "Do you want to proceed?\n❯ 1. Yes, and always allow\n")
        with self.assertRaises(SystemExit):
            run(self.h, "approve", "w", "--force")
        self.assertEqual(self.sends, [])

    def test_rule_deny_hard_refuses_even_force(self):
        self.h._capture = lambda n, hist=0: (
            "Bash command\n  rm -rf /etc/foo\nDo you want to proceed?\n❯ 1. Yes\n")
        with self.assertRaises(SystemExit):
            run(self.h, "approve", "w", "--force")
        self.assertEqual(self.sends, [])

    def test_ask_user_needs_force_and_automation_cannot_force(self):
        self.h._capture = lambda n, hist=0: "Do you want to proceed?\n❯ 1. Yes\n"
        with self.assertRaises(SystemExit):
            run(self.h, "approve", "w")
        os.environ["HUB_AGENT"] = "看门狗"
        with self.assertRaises(SystemExit):
            run(self.h, "approve", "w", "--force")
        os.environ["HUB_AGENT"] = "tester"
        run(self.h, "approve", "w", "--force")
        self.assertTrue(self.sends)

    def test_ask_info_unknown_agent(self):
        with self.assertRaises(SystemExit):
            run(self.h, "ask-info", "nope")


class PathScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_system_subdirs_rejected(self):
        ok, _, _ = self.h.safe_cwd("/usr/bin")
        self.assertFalse(ok)
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp),
                                                     "AGENTHUB_ROOT": str(self.tmp)})
        self.assertIsNone(ui._safe_cwd("/usr/bin"))

    def test_file_task_must_match_card_owner(self):
        out = Path(os.path.join(str(self.tmp), "out")); out.mkdir()
        (out / "a.txt").write_text("ok")
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(self.tmp)},
                                      "x": {"kind": "claude", "cwd": str(self.tmp)}}}))
        (self.tmp / "tasks.json").write_text(json.dumps({"items": [
            {"id": 1, "owner": "w", "start_cwd": str(self.tmp), "output_dirs": [str(out)]}]}))
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp),
                                                     "AGENTHUB_ROOT": str(self.tmp)})
        self.assertIn("error", ui.read_file(str(out / "a.txt"), agent="x", task_id="1"))
        self.assertEqual(ui.read_file(str(out / "a.txt"), agent="w", task_id="1")["text"], "ok")
        self.assertIn("error", ui.read_file(str(out / "a.txt"), agent="w", task_id="99"))


class SwitchUIFlagTest(unittest.TestCase):
    def test_ui_state_reports_switch_flags(self):
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = v
            (tmp / "agents.json").write_text(json.dumps(
                {"boss": "a", "agents": {"a": {"kind": "claude", "cwd": str(tmp),
                                               "switch_unconfirmed": True,
                                               "switch_suspect": "API Error: 401"}}}))
            ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(tmp),
                                                         "AGENTHUB_ROOT": str(tmp)})
            a = next(x for x in ui.state()["agents"] if x["name"] == "a")
            self.assertTrue(a["switch_unconfirmed"])
            self.assertIn("401", a["switch_suspect"])
        finally:
            util.safe_rmtree(tmp)


class RunTestsCleanupTest(unittest.TestCase):
    def test_no_glob_cleanup_of_mini_data(self):
        text = (util.ROOT / "run_tests.sh").read_text()
        self.assertNotIn("find $TMPDIR", text)
        self.assertNotIn("find \"$TMPDIR\"", text)
        self.assertIn("只清理本轮自建的临时目录", text)


if __name__ == "__main__":
    unittest.main()
