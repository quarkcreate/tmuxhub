import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import util


class StatusLineTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home-"))
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".claude" / "settings.json").write_text(json.dumps(
            {"statusLine": {"type": "command", "command": "cat >/dev/null; printf ORIGIN"}}))
        self.proj = Path(tempfile.mkdtemp(prefix="proj-"))
        self.env = {**os.environ, "HOME": str(self.home), "HUB_HOME": str(self.proj),
                    "HUB_AGENT": "a"}

    def tearDown(self):
        util.safe_rmtree(self.home)
        util.safe_rmtree(self.proj)

    def test_writes_state_and_calls_original(self):
        payload = {"model": {"display_name": "Opus"}, "workspace": {"current_dir": "/x y"},
                   "rate_limits": {"five_hour": {"used_percentage": 25, "resets_at": 123}},
                   "context_window": {"used_percentage": 40}}
        r = subprocess.run([sys.executable, str(util.ROOT / "statusline.py")],
                           input=json.dumps(payload), capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "ORIGIN")  # 用户原 statusline 仍生效
        d = json.loads((self.proj / "state" / "a.status.json").read_text())
        self.assertEqual(d["model"]["display_name"], "Opus")
        self.assertIn("_updated_ts", d)


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="usage-"))
        self.u = util.load_module(util.ROOT / "hubusage.py")
        self.u.CACHE.clear()

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_status_usage_missing_and_present(self):
        d = self.u.status_usage(self.tmp, "a")
        self.assertFalse(d["available"])
        self.assertIn("statusLine", d["reason"])
        (self.tmp / "a.status.json").write_text(json.dumps({
            "model": {"display_name": "Sonnet"}, "workspace": {"current_dir": "/w"},
            "rate_limits": {"five_hour": {"used_percentage": 30, "resets_at": 100},
                            "seven_day": {"used_percentage": 10, "resets_at": 200}},
            "context_window": {"used_percentage": 55}, "_updated_ts": 1}))
        d = self.u.status_usage(self.tmp, "a")
        self.assertEqual(d["model"], "Sonnet")
        self.assertEqual(d["five_hour"]["used"], 30)
        self.assertEqual(d["context_used"], 55)

    def test_balance_ollama_and_api_amounts(self):
        calls = []

        def fake_get(url, headers, timeout=5):
            calls.append((url, headers))
            if "api/balance" in url:
                return {"included": {"allowance_usd": 10, "balance_usd": 8,
                                     "period": {"until": "2026-12-15T00:00:00Z"}}}
            if "deepseek" in url:
                return {"balance_infos": [{"currency": "CNY", "total_balance": "12.5"}]}
            if "moonshot" in url:
                return {"data": {"available_balance": 7.25}}
            raise AssertionError(url)
        r = self.u.query_balance("ollama", None, "http://localhost:11434", http_get=fake_get)
        self.assertTrue(r["available"])
        self.assertEqual((r["remaining"], r["allowance"]), (8.0, 10))
        self.u.CACHE.clear()
        r = self.u.query_balance("deepseek", "sk-test", "https://api.deepseek.com/anthropic", http_get=fake_get)
        self.assertTrue(r["available"])
        self.assertEqual((r["remaining"], r["currency"]), (12.5, "CNY"))
        self.assertTrue(any("sk-test" in str(h) for _, h in calls))
        self.u.CACHE.clear()
        r = self.u.query_balance("kimi", "sk-k", "https://api.moonshot.cn/anthropic", http_get=fake_get)
        self.assertTrue(r["available"])

    def test_custom_base_url_does_not_send_key(self):
        calls = []
        r = self.u.query_balance("deepseek", "sk-secret",
                                 "https://example.com/anthropic",
                                 http_get=lambda *a, **k: calls.append(a) or {})
        self.assertFalse(r["available"])
        self.assertEqual(calls, [])
        self.assertNotIn("sk-secret", json.dumps(r))

    def test_missing_key_and_unknown_provider(self):
        r = self.u.query_balance("deepseek", None, None, http_get=lambda *a, **k: {})
        self.assertFalse(r["available"])
        self.assertIn("key", r["reason"])
        r = self.u.query_balance("qwen", "sk", None, http_get=lambda *a, **k: {})
        self.assertFalse(r["available"])
        self.assertTrue(r["console_url"])

    def test_agy_usage_parse_cache_and_no_account_leak(self):
        self.u.AGY_CACHE.clear()
        payload = {"command": {"data": {"groups": [
            {"name": "Gemini", "buckets": [
                {"window": "5h", "remaining_fraction": 0.8, "reset_time": 123},
                {"window": "weekly", "remaining_fraction": 0.3, "reset_time": 456}]},
            {"name": "Claude/GPT", "buckets": [{"window": "5h", "remaining_fraction": 1.0}]}],
            "account": {"email": "secret@example.com"}}}}

        class R:
            returncode = 0
            stdout = json.dumps(payload)
        calls = []

        def run(*a, **k):
            calls.append(a); return R()
        with mock.patch.object(self.u.time, "time", return_value=1000):
            r = self.u.agy_usage(run=run, cwd="/tmp")
        self.assertTrue(r["available"])
        self.assertEqual(len(r["buckets"]), 3)
        self.assertNotIn("secret@example.com", json.dumps(r))  # 账号信息不入结果/日志
        with mock.patch.object(self.u.time, "time", return_value=1599):
            self.u.agy_usage(run=run, cwd="/tmp")
        self.assertEqual(len(calls), 1)  # 10 分钟缓存
        with mock.patch.object(self.u.time, "time", return_value=1600):
            self.u.agy_usage(run=run, cwd="/tmp")
        self.assertEqual(len(calls), 2)
        with mock.patch.object(self.u.time, "time", return_value=1601):
            self.u.agy_usage(run=run, cwd="/tmp", force=True)
        self.assertEqual(len(calls), 3)  # 用户刷新绕过缓存
        self.assertFalse(self.u.agy_usage(run=lambda *a, **k: type("X", (), {"returncode": 1, "stdout": ""})(),
                                          cwd="/other")["available"])

    def test_agy_failure_keeps_previous_success_stale(self):
        self.u.AGY_CACHE.clear()
        self.u.AGY_FORCE_AT.clear()
        good = type("R", (), {"returncode": 0, "stdout": json.dumps({"data": {"groups": [
            {"name": "Gemini", "buckets": [{"window": "5h", "remaining_fraction": 0.7}]}
        ]}})})
        bad = type("R", (), {"returncode": 1, "stdout": ""})
        with mock.patch.object(self.u.time, "time", return_value=1000):
            first = self.u.agy_usage(run=lambda *a, **k: good(), cwd="/tmp")
        with mock.patch.object(self.u.time, "time", return_value=1601):
            failed = self.u.agy_usage(run=lambda *a, **k: bad(), cwd="/tmp", force=True)
        self.assertTrue(first["available"])
        self.assertTrue(failed["available"])
        self.assertTrue(failed["stale"])
        self.assertEqual(failed["buckets"], first["buckets"])

    def test_color_boundaries(self):
        c = self.u.color_by_remaining
        self.assertEqual([c(61), c(60), c(20), c(19), c(None)], ["ok", "warn", "warn", "danger", "unknown"])
        self.assertEqual(c(50, 40, 10), "ok")


class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home2-"))
        self.tmp = Path(tempfile.mkdtemp(prefix="proj2-"))
        sid = "11111111-2222-3333-4444-555555555555"
        d = self.home / ".claude" / "projects" / "-Users-x"
        d.mkdir(parents=True)
        lines = [
            {"type": "user", "message": {"content": "我自己的问题"}},
            {"type": "user", "message": {"content": "[来自 deepseek] 别人的消息"}},
            {"type": "user", "message": {"content": "[来自 看门狗] 提醒"}},
            {"type": "user", "message": {"content": "[来自 我] 面板发的"}},
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "<img src=x onerror=alert(1)>"}]}},
        ]
        (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "a", "agents": {"a": {"kind": "claude", "cwd": str(self.home), "session_id": sid}}}))
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        self.ui = util.load_module(util.ROOT / "ui.py",
                                   {"HUB_HOME": str(self.tmp), "AGENTHUB_ROOT": str(self.tmp),
                                    "HOME": str(self.home)})

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        util.safe_rmtree(self.home)
        util.safe_rmtree(self.tmp)

    def test_classification_and_untrusted_text(self):
        d = self.ui.conversation("a")
        self.assertTrue(d["available"])
        kinds = [m["kind"] for m in d["messages"]]
        self.assertEqual(kinds, ["me", "other", "system", "me", "ai"])
        self.assertEqual(d["messages"][-1]["text"], "<img src=x onerror=alert(1)>")  # 原样返回，前端转义

    def test_state_includes_usage(self):
        (self.tmp / "state").mkdir()
        (self.tmp / "state" / "a.status.json").write_text(json.dumps(
            {"model": {"display_name": "Opus"}, "context_window": {"used_percentage": 42},
             "_updated_ts": 1}))
        a = next(x for x in self.ui.state()["agents"] if x["name"] == "a")
        self.assertEqual(a["usage"]["status"]["model"], "Opus")
        self.assertEqual(a["usage"]["status"]["context_used"], 42)

    def test_agy_state_polling_is_gated_and_cached(self):
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        agy = fake_bin / "agy"
        calls = self.tmp / "agy-calls"
        agy.write_text("#!/bin/sh\nprintf x >> '" + str(calls) + "'\nprintf '%s' '{\"data\":{\"groups\":[{\"name\":\"Gemini\",\"buckets\":[{\"window\":\"5h\",\"remaining_fraction\":0.8}]}]}}'\n")
        agy.chmod(0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(fake_bin) + os.pathsep + old_path
        try:
            self.assertEqual(shutil.which("agy"), str(agy))
            (self.tmp / "agents.json").write_text(json.dumps(
                {"boss": "a", "agents": {"a": {"kind": "agy", "provider": "agy"}}}))
            self.ui.pane_pids = lambda: {"a": 123}
            self.ui.cli_running = lambda *args: True
            self.ui.status = lambda *args, **kwargs: ("idle", "空闲")
            self.ui.provider_config = lambda *args: {}
            self.ui.hubusage.query_balance = lambda *args: {"available": False}
            model_calls = []
            self.ui.agy_models = lambda *args, **kwargs: model_calls.append("agy models")
            self.ui.hubusage.AGY_CACHE.clear()
            self.ui.hubusage.AGY_FORCE_AT.clear()
            with mock.patch.object(self.ui.time, "time", return_value=1000):
                running_state = self.ui.state(poll_agy_usage=True)
            self.assertTrue(running_state["agents"][0]["running"])
            with mock.patch.object(self.ui.time, "time", return_value=1599):
                self.ui.state(poll_agy_usage=True)
            self.assertEqual(calls.read_text(), "x")
            for status, alive, poll, force in (("off", False, True, False),
                                                ("off", True, True, False),
                                                ("quota", True, True, False),
                                                ("idle", True, False, False)):
                self.ui.pane_pids = lambda alive=alive: ({"a": 123} if alive else {})
                self.ui.status = lambda *args, status=status, **kwargs: (status, status)
                result = self.ui.state(poll_agy_usage=poll)
                if not alive:
                    self.assertFalse(result["agents"][0]["running"])
            self.assertEqual(calls.read_text(), "x")
            with mock.patch.object(self.ui.time, "time", return_value=1600):
                self.ui.state(poll_agy_usage=True, refresh_agy_usage=True)
            self.assertEqual(calls.read_text(), "xx")
            with mock.patch.object(self.ui.time, "time", return_value=1610):
                self.ui.state(poll_agy_usage=True, refresh_agy_usage=True)
            self.assertEqual(calls.read_text(), "xx")
            self.assertEqual(model_calls, [], "page state polling must not enumerate agy models")
        finally:
            os.environ["PATH"] = old_path

    def test_agy_poll_query_requires_explicit_one(self):
        self.assertFalse(self.ui.should_poll_agy_usage({}))
        self.assertFalse(self.ui.should_poll_agy_usage({"poll_agy_usage": ["0"]}))
        self.assertTrue(self.ui.should_poll_agy_usage({"poll_agy_usage": ["1"]}))


if __name__ == "__main__":
    unittest.main()
