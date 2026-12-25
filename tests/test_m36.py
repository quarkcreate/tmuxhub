import contextlib
import io
import json
import os
import shutil
import time
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ModelSwitchTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self._saved_home = os.environ.get("HOME")
        self.home = self.tmp / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--model", "sonnet")
        self.h.pane_pids = lambda: {"a": 111}
        self.h.cli_running = lambda n, p=None: True

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._saved_home
        util.safe_rmtree(self.tmp)

    def set_agy_inline(self, enabled):
        run(self.h, "config", "set", "agy_inline_model_switch", "true" if enabled else "false")

    def test_same_provider_claude_restarts_with_resume_model_not_slash(self):
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        calls = []
        self.h._restart_with = lambda name, a, old=None, **kw: calls.append(
            (name, a.get("session_id"), a.get("provider"), a.get("model")))
        run(self.h, "model", "a", "--model", "opus")
        a = self.h.reg()["agents"]["a"]
        self.assertEqual((a["provider"], a["model"]), ("claude", "opus"))
        self.assertEqual(a["model_history"][-1]["mode"], "restart")
        self.assertEqual(calls, [("a", a["session_id"], "claude", "opus")])
        self.assertEqual(self.h.inbox_read("a"), [])  # 不再送 /model 改写全局 settings.json

    def test_cross_provider_restart_keeps_session_and_swaps_env(self):
        sid = self.h.reg()["agents"]["a"]["session_id"]
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        calls = []
        self.h._restart_with = lambda name, a, old=None: calls.append((a.get("session_id"), a.get("provider"), a.get("model")))
        run(self.h, "model", "a", "--provider", "ollama", "--model", "llama3")
        a = self.h.reg()["agents"]["a"]
        self.assertEqual(a["session_id"], sid)                 # 保留会话
        self.assertEqual((a["provider"], a["model"]), ("ollama", "llama3"))
        self.assertEqual(a["model_history"][-1]["mode"], "restart")
        self.assertEqual(calls, [(sid, "ollama", "llama3")])
        # 新 provider 的环境生效（env 临时文件里是 ollama 地址，命令里没有 key）
        cmd = self.h.build_launch("a", a)
        envfiles = list((self.tmp / "state").glob("env-*.sh"))
        body = "".join(f.read_text() for f in envfiles)
        self.assertIn("http://localhost:11434", body)

    def test_busy_cross_provider_is_pending_until_idle(self):
        self.h.detect_status = lambda n, a, p=None: ("ask", "", "")
        calls = []
        self.h._restart_with = lambda name, a, old=None, **kw: calls.append((name, kw.get("automatic")))
        run(self.h, "model", "a", "--provider", "ollama", "--model", "llama3")
        a = self.h.reg()["agents"]["a"]
        self.assertEqual(a["pending_provider"], "ollama")
        self.assertEqual(a["model_history"][-1]["mode"], "pending")
        self.assertEqual(calls, [])                            # 等确认时不重启
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.apply_pending_switches()
        a = self.h.reg()["agents"]["a"]
        self.assertNotIn("pending_provider", a)
        self.assertEqual((a["provider"], a["model"]), ("ollama", "llama3"))
        self.assertEqual(calls, [("a", True)])

    def test_agy_default_or_same_model_does_not_restart(self):
        run(self.h, "add", "g", "agy", "--model", "默认")
        calls = []
        self.h._restart_with = lambda name, a, old=None: calls.append(name)
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        run(self.h, "model", "g", "--model", "默认")
        run(self.h, "model", "g", "--model", "默认")
        self.assertEqual(calls, [])
        self.assertNotIn("switch_check", self.h.reg()["agents"]["g"])

    def test_agy_idle_switch_uses_slash_model_and_arms_fallback_check(self):
        self.set_agy_inline(True)
        run(self.h, "add", "g", "agy", "--model", "gemini-old")
        self.h.pane_pids = lambda: {"a": 111, "g": 112}
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.deliver_pass = lambda: None
        restarts = []
        self.h._restart_with = lambda name, a, old=None, **kw: restarts.append((name, a["model"], old))
        run(self.h, "model", "g", "--model", "claude-opus-5-5-thinking")
        a = self.h.reg()["agents"]["g"]
        self.assertEqual(a["model_history"][-1]["mode"], "inline")
        self.assertEqual(a["switch_check"]["mode"], "inline")
        self.assertEqual(self.h.inbox_read("g")[0]["text"], "/model claude-opus-5-5-thinking")
        self.assertEqual(restarts, [])
        marker = "#" + a["switch_check"]["probe_id"][:6]
        self.h._capture = lambda n, hist=0: f"[来自 系统] /model claude-opus-5-5-thinking {marker}\nAPI Error: model unavailable"
        self.assertEqual(self.h.check_switch_tick("g", a), "restart_fallback")
        self.assertEqual(restarts[0][1], "claude-opus-5-5-thinking")

    def test_agy_queued_busy_switch_uses_inline_when_idle(self):
        self.set_agy_inline(True)
        run(self.h, "add", "g", "agy", "--model", "gemini-old")
        self.h.pane_pids = lambda: {"a": 111, "g": 112}
        self.h.detect_status = lambda n, a, p=None: ("busy", "", "")
        self.h.deliver_pass = lambda: None
        self.h._restart_with = lambda *args, **kwargs: self.fail("idle queued agy switch must use /model")
        run(self.h, "model", "g", "--model", "claude-opus-5-5-thinking")
        self.assertEqual(self.h.reg()["agents"]["g"]["pending_model"], "claude-opus-5-5-thinking")
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.apply_pending_switches()
        a = self.h.reg()["agents"]["g"]
        self.assertEqual(a["model"], "claude-opus-5-5-thinking")
        self.assertEqual(a["switch_check"]["mode"], "inline")
        self.assertEqual(self.h.inbox_read("g")[0]["text"], "/model claude-opus-5-5-thinking")

    def test_agy_inline_timeout_falls_back_to_resume_model(self):
        self.set_agy_inline(True)
        run(self.h, "add", "g", "agy", "--model", "gemini-old")
        self.h.pane_pids = lambda: {"a": 111, "g": 112}
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.deliver_pass = lambda: None
        restarts = []
        self.h._restart_with = lambda name, a, old=None, **kw: restarts.append((a["model"], old))
        run(self.h, "model", "g", "--model", "claude-opus-5-5-thinking")
        a = self.h.reg()["agents"]["g"]
        self.h._capture = lambda n, hist=0: ""
        result = self.h.check_switch_tick("g", a, now=a["switch_check"]["since"] + 31)
        self.assertEqual(result, "restart_fallback")
        self.assertEqual(restarts, [("claude-opus-5-5-thinking", a["session_id"])])

    def test_agy_inline_switch_defaults_off_and_requires_config_to_enable(self):
        run(self.h, "add", "g", "agy", "--model", "gemini-old")
        self.h.pane_pids = lambda: {"a": 111, "g": 112}
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        restarts = []
        self.h._restart_with = lambda name, a, old=None, **kw: restarts.append((name, a["model"]))
        run(self.h, "model", "g", "--model", "claude-opus-5-5-thinking")
        a = self.h.reg()["agents"]["g"]
        self.assertFalse(self.h.hubconfig.load()["agy_inline_model_switch"])
        self.assertEqual(a["model_history"][-1]["mode"], "restart")
        self.assertEqual(restarts, [("g", "claude-opus-5-5-thinking")])
        self.assertEqual(self.h.inbox_read("g"), [])

        self.set_agy_inline(True)
        self.h.deliver_pass = lambda: None
        run(self.h, "model", "g", "--model", "gemini-next")
        a = self.h.reg()["agents"]["g"]
        self.assertEqual(a["switch_check"]["mode"], "inline")
        self.assertEqual([e["text"] for e in self.h.inbox_read("g")], ["/model gemini-next"])
        with self.assertRaises(SystemExit) as cm:
            run(self.h, "model", "g", "--model", "claude-sonnet-5-5")
        self.assertIn("尚未确认", str(cm.exception))
        self.assertEqual([e["text"] for e in self.h.inbox_read("g")], ["/model gemini-next"])

    def test_agy_pending_default_off_restarts_when_idle(self):
        run(self.h, "add", "g", "agy", "--model", "gemini-old")
        self.h.pane_pids = lambda: {"a": 111, "g": 112}
        self.h.detect_status = lambda n, a, p=None: ("busy", "", "")
        calls = []
        self.h._restart_with = lambda name, a, old=None, **kw: calls.append((name, kw.get("automatic")))
        run(self.h, "model", "g", "--model", "claude-opus-5-5-thinking")
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.apply_pending_switches()
        self.assertEqual(calls, [("g", True)])
        self.assertNotIn("switch_check", self.h.reg()["agents"]["g"])

    def test_agy_busy_switch_is_pending_and_ignore_clears_warning(self):
        run(self.h, "add", "g", "agy", "--model", "默认")
        self.h.pane_pids = lambda: {"a": 111, "g": 111}
        calls = []
        self.h._restart_with = lambda name, a, old=None: calls.append(name)
        self.h.detect_status = lambda n, a, p=None: ("ask", "", "")
        run(self.h, "model", "g", "--model", "gemini-real")
        a = self.h.reg()["agents"]["g"]
        self.assertEqual(a["pending_provider"], "agy")
        self.assertEqual(calls, [])
        with self.h.locked():
            r = self.h.reg(); r["agents"]["g"]["switch_unconfirmed"] = True
            self.h.save(self.h.AGENTS, r)
        run(self.h, "model", "g", "--ignore")
        self.assertFalse(self.h.reg()["agents"]["g"].get("switch_unconfirmed"))

    def test_missing_key_refused(self):
        self.h.keychain_get = lambda pid: None
        with self.assertRaises(SystemExit) as cm:
            run(self.h, "model", "a", "--provider", "deepseek", "--model", "deepseek-chat")
        self.assertIn("set-key", str(cm.exception))

    def test_agy_cannot_cross_provider(self):
        run(self.h, "add", "g", "agy")
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        with self.assertRaises(SystemExit):
            run(self.h, "model", "g", "--provider", "claude")

    def test_thinking_400_fallback_uses_summary_and_new_session(self):
        sid = self.h.reg()["agents"]["a"]["session_id"]
        launched = []
        self.h.launch = lambda name, a: launched.append(a.get("session_id"))
        self.h.tmux = lambda *a, **k: None
        self.h._capture = lambda name, history=0: ""
        self.h._summary_for = lambda name: "任务#1 [进行中] 做点事\n  备注"
        a = dict(self.h.reg()["agents"]["a"])
        self.h._fallback_summary("a", a, sid, "API Error 400 thinking signature invalid")
        a2 = self.h.reg()["agents"]["a"]
        self.assertNotEqual(a2["session_id"], sid)
        self.assertTrue(a2["summary_resumed"])
        self.assertIn("摘要", a2["resume_note"])
        self.assertEqual(launched, [a2["session_id"]])

    # ---- 返工：探测消息后才判错，历史字样不误判 ----
    def _set_switch(self, old_sid="old-sid"):
        with self.h.locked():
            r = self.h.reg(); a = r["agents"]["a"]
            a["switch_check"] = {"probe_id": "abcdef123456", "since": time.time(), "old_sid": old_sid}
            self.h.save(self.h.AGENTS, r)

    def test_history_errors_do_not_trigger_fallback(self):
        self.h.pane_pids = lambda: {"a": 111}
        self.h.cli_running = lambda n, p=None: True
        self._set_switch()
        sid = self.h.reg()["agents"]["a"]["session_id"]
        self.h._capture = lambda n, hist=0: (
            "旧历史：API Error: 400 thinking signature invalid\n400\n"
            "[来自 系统] （模型切换探测）请只回复 ok #abcdef\nok")
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"])
        self.assertEqual(res, "checking")
        self.assertEqual(self.h.reg()["agents"]["a"]["session_id"], sid)
        self.assertIn("switch_check", self.h.reg()["agents"]["a"])
        self.assertEqual(self.h.check_switch_tick("a", self.h.reg()["agents"]["a"], now=time.time() + 999), "ok")
        self.assertNotIn("switch_check", self.h.reg()["agents"]["a"])

    def test_error_after_probe_triggers_fallback_and_keeps_old_sid(self):
        self.h.pane_pids = lambda: {"a": 111}
        self.h.cli_running = lambda n, p=None: True
        old = "old-sid-123456"
        self._set_switch(old_sid=old)
        sid = self.h.reg()["agents"]["a"]["session_id"]
        launched = []
        self.h.launch = lambda n, a: launched.append(a["session_id"])
        self.h.tmux = lambda *a, **k: None
        self.h._summary_for = lambda n: "最近任务摘要"
        self.h._capture = lambda n, hist=0: (
            "旧历史 400 thinking signature\n[来自 系统] 探测 #abcdef\n"
            "API Error: 400 invalid thinking signature")
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"])
        self.assertEqual(res, "fallback")
        a = self.h.reg()["agents"]["a"]
        self.assertNotEqual(a["session_id"], sid)
        self.assertEqual(a["model_history"][-1]["old_session_id"], old)
        self.assertNotIn("switch_check", a)

    def test_probe_missing_waits_then_timeout_without_fallback(self):
        self._set_switch()
        sid = self.h.reg()["agents"]["a"]["session_id"]
        self.h._capture = lambda n, hist=0: "会话忙，还没看到探测消息"
        self.assertEqual(self.h.check_switch_tick("a", self.h.reg()["agents"]["a"]), "waiting")
        res = self.h.check_switch_tick("a", self.h.reg()["agents"]["a"], now=time.time() + 9999)
        self.assertEqual(res, "timeout")
        self.assertEqual(self.h.reg()["agents"]["a"]["session_id"], sid)  # 不因超时回退

    def test_restart_enqueues_probe_and_sets_check(self):
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        self.h.launch = lambda n, a: None
        self.h.tmux = lambda *a, **k: None
        self.h._capture = lambda n, hist=0: ""
        run(self.h, "model", "a", "--provider", "ollama", "--model", "llama3")
        a = self.h.reg()["agents"]["a"]
        self.assertIn("switch_check", a)
        probe = a["switch_check"]["probe_id"]
        es = self.h.inbox_read("a")
        self.assertTrue(any(e["id"] == probe and "探测" in e["text"] for e in es))

    def test_suggest_model_on_task(self):
        run(self.h, "task", "add", "T", "--to", "a", "--model", "opus")
        t = self.h.load(self.h.TASKS, {})["items"][0]
        self.assertEqual(t["suggest_model"], "opus")


if __name__ == "__main__":
    unittest.main()
