import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import util

FAKE_SECURITY = """#!/bin/sh
case "$1" in
  find-generic-password) printf '%s' "${FAKE_KEY:-}"; exit 0;;
  -i) printf '%s' "$*" > "${FAKE_SEC_ARGV:-/dev/null}"; cat > "${FAKE_SEC_STDIN:-/dev/null}"; exit 0;;
esac
exit 1
"""


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class QuickConnectTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--model", "x")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_detect_connections(self):
        home = Path(tempfile.mkdtemp(prefix="agenthub-home-"))
        try:
            (home / ".claude").mkdir()
            (home / ".claude" / ".credentials.json").write_text("{}")
            (home / ".gemini").mkdir()
            (home / ".gemini" / "google_accounts.json").write_text("{}")
            which = lambda c: f"/bin/{c}" if c in ("claude", "agy") else None
            http_ok = lambda url, timeout=2: "11434" in url
            key_get = lambda pid: pid == "deepseek"
            d = self.h.detect_connections(which=which, http_ok=http_ok, key_get=key_get, home=home)
            by = {i["id"]: i for i in d["items"]}
            self.assertTrue(by["claude"]["available"])
            self.assertTrue(by["ollama"]["available"])
            self.assertTrue(by["agy"]["available"])
            self.assertTrue(by["deepseek"]["available"])
            self.assertFalse(by["kimi"]["available"])
            self.assertEqual(d["recommend"], "claude")
        finally:
            util.safe_rmtree(home)

    def test_login_starts_official_command_in_window(self):
        calls = []

        class R:
            returncode = 0
            stdout = ""

        self.h.tmux = lambda *a, **k: (calls.append(a), R())[1]
        run(self.h, "login", "ollama")
        joined = " ".join(" ".join(map(str, c)) for c in calls)
        self.assertIn("_login-ollama", joined)
        self.assertIn("ollama signin", joined)

    def test_helper_role_bootstrap(self):
        run(self.h, "add", "helper", "claude", "--model", "x")
        run(self.h, "role", "helper", "配置助手", "--helper")
        a = self.h.reg()["agents"]["helper"]
        self.assertTrue(a.get("helper"))
        self.assertIn("配置助手", self.h.bootstrap("helper", a))
        run(self.h, "role", "helper", "普通成员")
        a = self.h.reg()["agents"]["helper"]
        self.assertFalse(a.get("helper"))


class RequestKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.bin = self.tmp / "bin"; self.bin.mkdir()
        (self.bin / "security").write_text(FAKE_SECURITY)
        (self.bin / "security").chmod(0o755)
        util.fake_secret_tool(self.bin)
        os.environ.update(PATH=f"{self.bin}:{os.environ.get('PATH', '')}",
                          FAKE_SEC_ARGV=str(self.tmp / "sec.argv"),
                          FAKE_SEC_STDIN=str(self.tmp / "sec.stdin"))
        self.h = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_key_flow_never_leaks_key(self):
        req = self.h.key_request_create("deepseek")
        self.assertTrue((self.tmp / "state" / "key_request.json").exists())
        self.assertNotIn("sk-secret-123", (self.tmp / "state" / "key_request.json").read_text())
        self.assertEqual(self.h.key_request_pending()["nonce"], req["nonce"])
        ok, msg = self.h.key_request_submit(req["nonce"], "sk-secret-123")
        self.assertTrue(ok)
        self.assertIn("已接入", msg)
        # key 只在 security 的 stdin，不在 argv
        self.assertNotIn("sk-secret-123", (self.tmp / "sec.argv").read_text())
        self.assertIn("sk-secret-123", (self.tmp / "sec.stdin").read_text())
        # 请求/结果/日志/收件箱里都没有 key
        self.assertNotIn("sk-secret-123", (self.tmp / "state" / "key_result.json").read_text())
        self.assertFalse((self.tmp / "log" / "messages.log").exists())
        self.assertEqual(self.h.inbox_read("a"), [])
        d = self.h.key_request_wait(req["nonce"], timeout=2)
        self.assertTrue(d["ok"])

    def test_wrong_nonce_rejected(self):
        self.h.key_request_create("deepseek")
        ok, msg = self.h.key_request_submit("bad-nonce", "sk-x")
        self.assertFalse(ok)
        self.assertIn("过期", msg)

    def test_ui_connect_helper_commands(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp), "AGENTHUB_ROOT": str(self.tmp)})
        calls = []
        ui.sh = lambda *a, **k: (calls.append(a), "ok")[1]
        ui.action({"act": "connect_helper", "provider": "claude"})
        joined = " ".join(" ".join(map(str, c)) for c in calls)
        self.assertIn("add", joined)
        self.assertIn("--provider", joined)
        self.assertIn("--helper", joined)
        self.assertIn("up", joined)


if __name__ == "__main__":
    unittest.main()
