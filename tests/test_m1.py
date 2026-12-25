import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import util

HUB_OK = shutil.which("tmux") is not None


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


def write_state(tmp, name, state, detail="", since=None):
    d = Path(tmp) / "state"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps({
        "state": state, "since": since if since is not None else time.time(), "detail": detail
    }))


class PureTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.m = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_hook_mapping(self):
        hs = util.load_module(util.ROOT / "hooks.py")
        self.assertEqual(hs.decide("UserPromptSubmit", {"prompt": "hi"})[0], "busy")
        self.assertEqual(hs.decide("Stop", {}), ("idle", "turn_end"))
        self.assertEqual(hs.decide("SessionStart", {"source": "startup"})[0], "idle")
        self.assertEqual(hs.decide("SessionEnd", {"reason": "x"})[0], "off")
        self.assertEqual(hs.decide("Notification", {"notification_type": "permission_prompt"})[0], "ask")
        self.assertEqual(hs.decide("Notification", {"notification_type": "idle_prompt"})[0], "idle")
        self.assertIsNone(hs.decide("Notification", {"notification_type": "something_else"})[0])
        self.assertEqual(hs.decide("StopFailure", {"error": "rate_limit"})[0], "off")
        # M3：quota_auto_resume_fired = 恢复运行，不是额度用完
        st, detail = hs.decide("Notification", {"notification_type": "quota_auto_resume_fired"})
        self.assertEqual(st, "busy")
        self.assertNotIn("quota", detail.lower())

    def test_detect_uses_fresh_hook_state(self):
        cap = lambda h: "nothing"
        q = lambda k, t: False
        sd = self.tmp / "state"
        write_state(self.tmp, "a", "busy")
        self.assertEqual(self.m.hubstate.detect("a", "claude", True, True, cap, q, sd)[0], "busy")
        write_state(self.tmp, "a", "ask")
        self.assertEqual(self.m.hubstate.detect("a", "claude", True, True, cap, q, sd)[0], "ask")
        write_state(self.tmp, "a", "off", detail="reason=exit")
        # off 状态文件不直接信，屏幕兜底
        self.assertEqual(self.m.hubstate.detect("a", "claude", True, True, cap, q, sd)[0], "idle")

    def test_detect_rate_limit_detail_is_quota(self):
        sd = self.tmp / "state"
        write_state(self.tmp, "a", "off", detail="error=rate_limit")
        st, label, src = self.m.hubstate.detect("a", "claude", True, True, lambda h: "", lambda k, t: False, sd)
        self.assertEqual(st, "quota")
        self.assertEqual(src, "hook")

    def test_detect_auto_resume_is_not_quota(self):
        sd = self.tmp / "state"
        write_state(self.tmp, "a", "busy", detail="auto_resume")
        st, _, src = self.m.hubstate.detect("a", "claude", True, True, lambda h: "", lambda k, t: False, sd)
        self.assertEqual(st, "busy")
        self.assertEqual(src, "hook")

    def test_detect_stale_busy_falls_back_to_screen(self):
        sd = self.tmp / "state"
        write_state(self.tmp, "a", "busy", since=time.time() - 9999)
        cap = lambda h: "✻ Thinking… (3s · esc to interrupt)\n❯ "
        st, _, src = self.m.hubstate.detect("a", "claude", True, True, cap, lambda k, t: False, sd)
        self.assertEqual((st, src), ("busy", "screen"))

    def test_detect_non_claude_ignores_state_file(self):
        sd = self.tmp / "state"
        write_state(self.tmp, "a", "busy")
        st, _, src = self.m.hubstate.detect("a", "agy", True, True, lambda h: "idle screen", lambda k, t: False, sd)
        self.assertEqual((st, src), ("idle", "screen"))

    def test_detect_not_running(self):
        sd = self.tmp / "state"
        self.assertEqual(self.m.hubstate.detect("a", "claude", True, False, lambda h: "", None, sd)[:2], ("off", "已退出"))
        self.assertEqual(self.m.hubstate.detect("a", "claude", False, False, lambda h: "", None, sd)[:2], ("off", "未运行"))

    def test_start_cmd_injects_hook_settings(self):
        run(self.m, "add", "c", "claude", "--model", "x")
        a = self.m.reg()["agents"]["c"]
        cmd = self.m.start_cmd("c", a)
        self.assertIn("--settings", cmd)
        p = self.m.hook_settings_path("c")
        self.assertTrue(p.exists())
        hooks = json.loads(p.read_text())["hooks"]
        self.assertEqual(len(hooks), 9)
        self.assertIn("PreToolUse", hooks)
        self.assertIn("StopFailure", hooks)

    def test_decide_matrix(self):
        d = self.m.decide
        now = 1000.0
        q = {"status": "queued", "tries": 0}
        self.assertEqual(d(q, "idle", now, False), "send")
        # 未发送过时，即使屏幕上已有相同文本，也绝不算已送达（M2）
        self.assertEqual(d(q, "idle", now, True), "send")
        self.assertEqual(d(q, "busy", now, False), "wait")
        self.assertEqual(d(q, "ask", now, False), "wait")
        self.assertEqual(d(q, "off", now, False), "wait")
        sent = {"status": "queued", "tries": 1, "sent_ts": now}
        self.assertEqual(d(sent, "idle", now + 1, True), "delivered")     # 已发送且屏幕见短码才算送达
        self.assertEqual(d(sent, "idle", now + 5, False), "wait")          # 确认窗口内等
        self.assertEqual(d(sent, "idle", now + 40, False), "send")         # 超时重试
        sent3 = {"status": "queued", "tries": 3, "sent_ts": now}
        self.assertEqual(d(sent3, "idle", now + 40, False), "failed")      # 3 次失败
        self.assertEqual(d({"status": "delivered"}, "idle", now, False), "skip")

    def test_panel_slash_messages_are_raw_only_for_single_line_user(self):
        pasted = []
        self.m.tmux = lambda *args, **kwargs: pasted.append((args, kwargs))
        self.addCleanup(setattr, self.m.time, "sleep", self.m.time.sleep)
        self.m.time.sleep = lambda *_: None
        def last_load():
            loads = [kw.get("inp") for args, kw in pasted if args and args[0] == "load-buffer"]
            return loads[-1] if loads else None
        util.panel_secret(self.m.HOME)

        def signed(**e):
            e = dict({"id": "abcdef123456", "from": "main/我", "source": "panel", "via": "panel"}, **e)
            return dict(e, sig=self.m.hubstate.panel_sig(self.m._panel_secret(), self.m.PROJECT, e))
        direct_texts = ("/compact", "/model opus")
        for text in direct_texts:
            self.m._paste("a", signed(text=text))
            self.assertEqual(last_load(), text)
        for entry in (
            signed(text="/compact\nnext"), signed(text="/compact", **{"from": "main/coder"}),
            signed(text="/compact", source=None), signed(text="hello"), signed(text="/Users/x 看看"), signed(text="/tmp/a.png"),
        ):
            self.m._paste("a", entry)
            self.assertEqual(last_load(), f"[来自 {entry['from']}] {entry['text']} #abcdef")
        for entry in ({"id": "abcdef123456", "from": "main/我", "source": "panel", "text": "/compact"},
                      dict(signed(text="/compact"), text="/clear")):  # 没签名、签名后改过：都不能当斜杠命令直送
            self.m._paste("a", entry)
            self.assertRegex(last_load(), r"^\[来自 (main/用户（终端）|来源未核实)\] /")

    def test_panel_slash_is_not_retried_after_raw_paste(self):
        run(self.m, "add", "fake", "claude", "--model", "x")
        self.m.pane_pids = lambda: {"fake": 123}
        self.m.cli_running = lambda *args: True
        self.m.detect_status = lambda *args: ("idle", "空闲", "test")
        self.m._capture = lambda *args: ""
        pasted = []
        self.m._paste = lambda *args: pasted.append(args)
        util.panel_secret(self.m.HOME); self.m._PANEL_OK = True
        entry = self.m.deliver("fake", "/compact", sender="main/我", extra={"source": "panel"})
        self.assertEqual(self.m.inbox_read("fake")[0]["status"], "delivered")
        self.m.deliver_pass()
        self.assertEqual(len(pasted), 1)
        self.assertEqual(self.m.inbox_read("fake")[0]["status"], "delivered")

    def test_inbox_thread_safety(self):
        n = 20
        threads = [threading.Thread(target=self.m.inbox_append, args=("x", "s", f"m{i}")) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        es = self.m.inbox_read("x")
        self.assertEqual(len(es), n)
        self.assertEqual(len({e["id"] for e in es}), n)  # id 唯一，无覆盖

    def test_task_done_notifies_boss(self):
        run(self.m, "add", "boss", "claude", "--model", "x", "--boss")
        run(self.m, "add", "w", "claude", "--model", "x")
        run(self.m, "task", "add", "T", "--to", "w")
        run(self.m, "task", "done", "1", "done!")
        texts = "\n".join(e["text"] for e in self.m.inbox_read("boss"))
        self.assertIn("完成", texts)
        self.assertIn("done!", texts)

    def test_inbox_roundtrip_and_mark_read(self):
        e = self.m.inbox_append("x", "s", "hello")
        self.assertEqual(e["status"], "queued")
        # 模拟已投递
        self.m.inbox_write("x", [dict(e, status="delivered", delivered_ts="t")])
        out = run(self.m, "inbox", "x")
        self.assertIn("hello", out)
        self.assertTrue(self.m.inbox_read("x")[0]["read"])
        self.assertIn("没有未读", run(self.m, "inbox", "x"))
        self.assertIn("hello", run(self.m, "inbox", "x", "--all"))


@unittest.skipUnless(HUB_OK, "需要 tmux")
class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.sock, self.sess = env["HUB_TMUX_SOCKET"], env["HUB_SESSION"]
        self.m = util.load_hub(env)
        self.recv = self.tmp / "recv.log"
        self.fake = self.tmp / "fakecli.py"
        self.fake.write_text(
            "import sys\n"
            f"open({str(self.recv)!r}, 'w').close()\n"
            "print('FAKE READY', flush=True)\n"
            "for line in sys.stdin:\n"
            f"    with open({str(self.recv)!r}, 'a') as f: f.write(line)\n"
            "    print('RECV:' + line.strip(), flush=True)\n")
        self.tm = lambda *a: subprocess.run(["tmux", "-L", self.sock, *a], capture_output=True, text=True)
        self.tm("new-session", "-d", "-s", self.sess, "-n", "_saver")
        # 与真实 launch 一致：用 shell 包装（含 ; exec $SHELL），cli_running 才能识别为在跑
        self.tm("new-window", "-d", "-t", self.sess, "-n", "fake",
                f"sleep 0.1; python3 {self.fake}; echo bye; exec $SHELL")
        time.sleep(0.6)

    def tearDown(self):
        self.tm("kill-server")
        util.safe_rmtree(self.tmp)

    def _status(self, name):
        return self.m.detect_status(name, self.m.reg()["agents"][name])[0]

    def test_panel_slash_delivers_once_without_metadata(self):
        run(self.m, "add", "fake", "claude", "--model", "x")
        write_state(self.tmp, "fake", "idle")
        util.panel_secret(self.m.HOME); self.m._PANEL_OK = True
        entry = self.m.deliver("fake", "/compact", sender="main/我", extra={"source": "panel"})
        self.assertEqual(self.m.inbox_read("fake")[0]["status"], "delivered")
        self.m.deliver_pass()
        lines = [line for line in self.recv.read_text().splitlines() if line.strip()]
        self.assertEqual(lines, ["/compact"])
        logged = (self.tmp / "log" / "messages.log").read_text()
        self.assertIn("main/我 -> fake: /compact", logged)
        self.assertIn("#" + entry["id"][:6], logged)

    def test_messages_queue_while_busy_and_ask_then_deliver_on_idle(self):
        run(self.m, "add", "fake", "claude", "--model", "x")
        write_state(self.tmp, "fake", "busy")
        self.assertEqual(self._status("fake"), "busy")
        for i in range(5):
            run(self.m, "send", "fake", f"busy-msg-{i}")
        write_state(self.tmp, "fake", "ask", detail="permission_prompt")
        self.assertEqual(self._status("fake"), "ask")
        for i in range(5):
            run(self.m, "send", "fake", f"ask-msg-{i}")
        time.sleep(0.3)
        # 忙/等确认期间：一条都没粘贴进会话
        self.assertEqual(self.recv.read_text(), "")
        es = self.m.inbox_read("fake")
        self.assertEqual(len(es), 10)
        self.assertTrue(all(e["status"] == "queued" for e in es))

        write_state(self.tmp, "fake", "idle")
        for _ in range(16):  # 单轮 1 条 + 下轮确认，10 条需要约 11 轮
            self.m.deliver_pass(confirm_sec=0.05)
            time.sleep(0.35)
            if all(e["status"] == "delivered" for e in self.m.inbox_read("fake")):
                break
        es = self.m.inbox_read("fake")
        self.assertTrue(all(e["status"] == "delivered" for e in es), [e["status"] for e in es])
        lines = [l for l in self.recv.read_text().splitlines() if l.strip()]
        self.assertEqual(len(lines), 10)
        for i in range(5):
            self.assertIn(f"busy-msg-{i}", self.recv.read_text())
            self.assertIn(f"ask-msg-{i}", self.recv.read_text())
        for e in es:  # M2：每条消息投递时带唯一短码，送达确认只认自己的短码
            self.assertIn("#" + e["id"][:6], self.recv.read_text())

    def test_duplicate_text_messages_both_delivered(self):
        # M2：两条相同文本不能被“屏幕上已有相同文本”误判为已送达
        run(self.m, "add", "fake", "claude", "--model", "x")
        write_state(self.tmp, "fake", "idle")
        self.m.inbox_append("fake", "tester", "就绪")
        self.m.inbox_append("fake", "tester", "就绪")
        for _ in range(6):
            self.m.deliver_pass(confirm_sec=0.05)
            time.sleep(0.35)
        es = self.m.inbox_read("fake")
        self.assertTrue(all(e["status"] == "delivered" for e in es), [e["status"] for e in es])
        self.assertTrue(all(e["tries"] == 1 for e in es), [e["tries"] for e in es])
        self.assertEqual(len([l for l in self.recv.read_text().splitlines() if l.strip()]), 2)

    def test_one_message_per_target_per_round(self):
        # M1：单轮每个目标最多投 1 条，避免 hook 状态尚未落地时连发
        run(self.m, "add", "fake", "claude", "--model", "x")
        write_state(self.tmp, "fake", "idle")
        for i in range(3):
            self.m.inbox_append("fake", "tester", f"m{i}")
        self.m.deliver_pass(confirm_sec=0.05)
        es = self.m.inbox_read("fake")
        self.assertEqual(sum(1 for e in es if e.get("tries", 0) == 1), 1)
        self.assertEqual(sum(1 for e in es if e.get("tries", 0) == 0), 2)

    def test_recheck_status_before_paste(self):
        # M1：粘贴前最后一刻重新判状态；第二次读到 ask 就不投
        run(self.m, "add", "fake", "claude", "--model", "x")
        write_state(self.tmp, "fake", "idle")
        self.m.inbox_append("fake", "tester", "hello")
        calls = {"n": 0}
        real = self.m.detect_status

        def fake(name, a, pids=None):
            calls["n"] += 1
            return (("idle" if calls["n"] == 1 else "ask"), "", "")

        self.m.detect_status = fake
        try:
            self.m.deliver_pass(confirm_sec=0.05)
        finally:
            self.m.detect_status = real
        self.assertEqual(self.m.inbox_read("fake")[0]["tries"], 0)
        self.assertGreaterEqual(calls["n"], 2)

    def test_deliverd_uses_code_dir_and_lifecycle(self):
        # H1：后台循环必须用代码目录里的 hub，而不是 $HUB_HOME/hub
        for cmd in (self.m._saver_cmd(), self.m._deliverd_cmd()):
            self.assertIn(str(util.ROOT / "hub"), cmd)
            self.assertNotIn(str(self.tmp / "hub"), cmd)
        self.assertFalse(self.m.deliverd_running())
        self.assertTrue(self.m.ensure_deliverd())     # H2：不在跑就拉起
        time.sleep(0.6)
        self.assertTrue(self.m.deliverd_running())
        self.assertFalse(self.m.ensure_deliverd())    # 已在跑不重复拉

    def test_failed_after_three_tries_and_notifies_boss(self):
        # boss = fake，另起一个“吞输入”的会话 silent（sleep 忽略粘贴，永远确认不到）
        run(self.m, "add", "fake", "claude", "--model", "x")   # 第一个 = boss
        run(self.m, "add", "silent", "claude", "--model", "x")
        # 关掉终端回显再 sleep：粘贴进去不会出现在屏幕上，模拟“投递后永远确认不到”
        self.tm("new-window", "-d", "-t", self.sess, "-n", "silent", "stty -echo; sleep 300; exec $SHELL")
        time.sleep(0.6)
        self.m.deliver("silent", "never-confirmed")
        # 多给几轮余量：全套测试并行负载高时 tmux 可能慢一拍，但 3 次后必须失败
        for _ in range(15):
            self.m.deliver_pass(confirm_sec=0)
            es = self.m.inbox_read("silent")
            if es and es[0].get("status") == "failed":
                break
            time.sleep(0.2)
        es = self.m.inbox_read("silent")
        self.assertEqual(es[0]["status"], "failed")
        self.assertEqual(es[0]["tries"], 3)
        notes = [e for e in self.m.inbox_read("fake") if e["from"] == "投递器"]
        self.assertTrue(notes, "失败应通知 boss")


if __name__ == "__main__":
    unittest.main()
