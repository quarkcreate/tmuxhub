"""1.1.18 首修：向导 act=setup 按成员真实结果返回（真实 hub add/tmux 假脚本，不碰真 CLI）。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

import util


class SetupResultTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.bin = self.root / "bin"
        self.bin.mkdir(parents=True, exist_ok=True)
        tmux = self.bin / "tmux"
        tmux.write_text("#!/bin/sh\nexit 0\n")
        tmux.chmod(0o755)
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.work = Path(tempfile.mkdtemp(prefix="agentdemo-app-", dir=str(util.TMPBASE)))
        msg = self.ui.action({"act": "project_new", "name": "p1", "title": "一", "workdir": str(self.work)})
        self.assertIn("p1", str(msg))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)
        util.safe_rmtree(self.work)

    def _agents(self):
        p = self.root / "projects" / "p1" / "agents.json"
        return json.loads(p.read_text())["agents"]

    def test_setup_returns_real_per_member_results_and_no_cli_hint(self):
        with self.ui.use_project("p1"):
            base = set(self._agents())
            add = self.ui.action({"act": "add", "name": "dup", "provider": "claude"})
            self.assertIn("已启动", str(add))
            self.assertNotIn("hub up", str(add))
            res = self.ui.action({"act": "setup", "members": [
                {"name": "a", "provider": "claude"},
                {"name": "dup", "provider": "claude"},
                {"name": "b", "provider": "codex", "model": "gpt-6.3-astra"},
                {"name": "bad name", "provider": "claude"},
            ]})
        self.assertIsInstance(res, dict)
        self.assertFalse(res["ok"])
        self.assertEqual(res["created"], ["a", "b"])
        self.assertEqual([f["name"] for f in res["failed"]], ["dup", "bad name"])
        by = {f["name"]: f["reason"] for f in res["failed"]}
        self.assertIn("已存在", by["dup"])
        self.assertIn("名字不合法", by["bad name"])
        for f in res["failed"]:
            self.assertNotIn("hub attach", f["reason"])
            self.assertNotIn("hub up", f["reason"])
        self.assertEqual([r["ok"] for r in res["results"]], [True, False, True, False])
        agents = self._agents()
        self.assertEqual(set(agents) - base, {"a", "b", "dup"})
        self.assertNotIn("bad name", agents)
        self.assertIn("session_id", agents["a"])

    def test_setup_retry_only_remaining_does_not_duplicate(self):
        with self.ui.use_project("p1"):
            base = set(self._agents())
            self.ui.action({"act": "add", "name": "dup", "provider": "claude"})
            res1 = self.ui.action({"act": "setup", "members": [
                {"name": "a", "provider": "claude"},
                {"name": "dup", "provider": "claude"},
            ]})
            before = self._agents()
            # 弹窗里只把失败那个改个名，再点一次：只发剩下的（a 不再重发，不报已存在）
            res2 = self.ui.action({"act": "setup", "members": [
                {"name": "dup2", "provider": "claude"},
            ]})
        self.assertEqual(res1["created"], ["a"])
        self.assertEqual([f["name"] for f in res1["failed"]], ["dup"])
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["created"], ["dup2"])
        self.assertEqual(res2["failed"], [])
        after = self._agents()
        self.assertEqual(set(after) - base, {"a", "dup", "dup2"})
        self.assertEqual(after["a"]["session_id"], before["a"]["session_id"])

    def test_setup_all_ok_and_skipped(self):
        with self.ui.use_project("p1"):
            base = set(self._agents())
            res = self.ui.action({"act": "setup", "members": [
                {"name": "a", "provider": "claude"},
                {"name": "skipme", "provider": "claude", "skip": True},
                {"name": "b", "provider": "codex"},
            ]})
            none = self.ui.action({"act": "setup", "members": [{"name": "x", "provider": "claude", "skip": True}]})
        self.assertTrue(res["ok"])
        self.assertEqual(res["created"], ["a", "b"])
        self.assertEqual(res["failed"], [])
        self.assertEqual(set(self._agents()) - base, {"a", "b"})
        self.assertFalse(none["ok"])
        self.assertEqual(none["created"], [])

    def test_setup_reports_created_but_not_started(self):
        # hub up 对单个会话启动失败仍返回 0：要从输出里认出来，不能算成功
        tmux = self.bin / "tmux"
        tmux.write_text('#!/bin/sh\ncase "$*" in *new-window*boom*) echo "no server" >&2; exit 1;; esac\nexit 0\n')
        with self.ui.use_project("p1"):
            res = self.ui.action({"act": "setup", "members": [
                {"name": "fine", "provider": "claude"},
                {"name": "boom", "provider": "claude"},
            ]})
        self.assertEqual(res["created"], ["fine", "boom"])
        self.assertEqual(res["failed"], [])
        self.assertEqual([x["name"] for x in res["not_started"]], ["boom"], res)
        self.assertTrue(res["not_started"][0]["reason"])
        self.assertNotIn("hub attach", res["not_started"][0]["reason"])
        self.assertFalse(res["ok"])
        self.assertFalse(res["started"])

    def test_setup_key_save_failure_stops_that_member(self):
        # 假 security 永远失败：Key 保存失败的成员不建会话，原因不带 Key
        sec = self.bin / "security"
        sec.write_text("#!/bin/sh\necho '模拟钥匙串不可用' >&2\nexit 1\n")
        sec.chmod(0o755)
        with self.ui.use_project("p1"):
            res = self.ui.action({"act": "setup", "members": [
                {"name": "ds", "provider": "deepseek", "key": "sk-secret-185"},
                {"name": "c1", "provider": "claude"},
            ]})
        self.assertFalse(res["ok"])
        self.assertEqual(res["created"], ["c1"])
        self.assertEqual([f["name"] for f in res["failed"]], ["ds"])
        self.assertNotIn("sk-secret-185", res["failed"][0]["reason"])
        self.assertNotIn("ds", self._agents())


if __name__ == "__main__":
    unittest.main()
