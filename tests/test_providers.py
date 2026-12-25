import contextlib
import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import util

FAKE_SECURITY = """#!/bin/sh
case "$1" in
  find-generic-password) printf '%s' "${FAKE_KEY:-}"; exit 0;;
  add-generic-password) printf '%s\\n' "$*" >> "${FAKE_KC_LOG:-/dev/null}"; exit 0;;
  -i) printf '%s' "$*" > "${FAKE_SEC_ARGV:-/dev/null}"; cat > "${FAKE_SEC_STDIN:-/dev/null}"; exit 0;;
esac
exit 1
"""

FAKE_CURL = """#!/bin/sh
printf '%s\\n' "$@" > "${FAKE_CURL_ARGV:-/dev/null}"
cat > "${FAKE_CURL_STDIN:-/dev/null}"
printf '%s' "${FAKE_CURL_BODY:-}"
printf '\\n%s' "${FAKE_CURL_CODE:-200}"
"""


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agenthub-prov-"))
        self.saved = dict(os.environ)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "security").write_text(FAKE_SECURITY)
        (self.bin / "security").chmod(0o755)
        util.fake_secret_tool(self.bin)
        (self.bin / "curl").write_text(FAKE_CURL)
        (self.bin / "curl").chmod(0o755)
        self.home = self.tmp / "home"
        self.home.mkdir()
        os.environ.update({
            "HOME": str(self.home),
            "HUB_HOME": str(self.tmp), "HUB_SESSION": "t", "HUB_TMUX_SOCKET": "t", "HUB_AGENT": "tester",
            "PATH": f"{self.bin}:{os.environ.get('PATH', '')}",
            "FAKE_KEY": "sk-test-123", "FAKE_KC_LOG": str(self.tmp / "kc.log"),
            "FAKE_CURL_ARGV": str(self.tmp / "curl.argv"), "FAKE_CURL_STDIN": str(self.tmp / "curl.stdin"),
            "FAKE_SEC_ARGV": str(self.tmp / "sec.argv"), "FAKE_SEC_STDIN": str(self.tmp / "sec.stdin"),
        })

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def hub(self):
        return util.load_module(util.ROOT / "hub")

    # ---- providers.json ----
    def test_providers_parse(self):
        m = self.hub()
        provs = m.load_providers()
        for pid in ("claude", "ollama", "deepseek", "kimi", "glm", "qwen", "agy"):
            self.assertIn(pid, provs)
            p = provs[pid]
            for field in ("id", "name", "kind", "base_url", "needs_key", "default_model", "models", "extra_env", "tips"):
                self.assertIn(field, p, f"{pid}.{field}")
            self.assertIn(p["kind"], ("claude-shell", "agy"))

    def test_provider_add_sets_provider_and_default_model(self):
        m = self.hub()
        run(m, "add", "ds", "--provider", "deepseek")
        a = m.reg()["agents"]["ds"]
        self.assertEqual((a["kind"], a["provider"], a["model"]), ("claude", "deepseek", "deepseek-chat"))

    def test_legacy_kind_maps_to_provider(self):
        m = self.hub()
        run(m, "add", "old", "ollama", "--model", "llama3")
        a = m.reg()["agents"]["old"]
        self.assertEqual((a["kind"], a["provider"], a["model"]), ("ollama", "ollama", "llama3"))

    def test_unknown_provider_rejected(self):
        m = self.hub()
        with self.assertRaises(SystemExit):
            run(m, "add", "x", "--provider", "nope")

    # ---- 启动命令与 key 不外泄 ----
    def test_launch_command_has_no_key_and_env_file_is_600(self):
        m = self.hub()
        run(m, "add", "ds", "--provider", "deepseek")
        a = m.reg()["agents"]["ds"]
        cmd = m.build_launch("ds", a)
        self.assertNotIn("sk-test-123", cmd)               # key 不进命令字符串
        self.assertIn("set -a; .", cmd)
        files = list((self.tmp / "state").glob("env-*.sh"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)  # 600 权限
        body = files[0].read_text()
        self.assertIn("sk-test-123", body)                 # key 在 env 文件里
        self.assertIn("https://api.deepseek.com/anthropic", body)

    def test_cleanup_stale_env_files(self):
        m = self.hub()
        d = self.tmp / "state"; d.mkdir()
        old = d / "env-old.sh"; old.write_text("export X=1\n")
        os.utime(old, (0, 0))
        new = d / "env-new.sh"; new.write_text("export Y=2\n")
        m._cleanup_env_files(max_age=60)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_missing_key_fails_fast(self):
        os.environ["FAKE_KEY"] = ""
        m = self.hub()
        run(m, "add", "ds", "--provider", "deepseek")
        with self.assertRaises(SystemExit):
            m.build_launch("ds", m.reg()["agents"]["ds"])

    # ---- 钥匙串 ----
    def test_keychain_set_then_get(self):
        m = self.hub()
        ok, _ = m.keychain_set("deepseek", "sk-abc")
        self.assertTrue(ok)
        # S1：key 不在 security 的 argv 里，只在 stdin 命令中
        argv = (self.tmp / "sec.argv").read_text()
        stdin = (self.tmp / "sec.stdin").read_text()
        self.assertNotIn("sk-abc", argv)
        self.assertIn("sk-abc", stdin)
        if util.IS_DARWIN:
            self.assertEqual(argv.strip(), "-i")
            self.assertIn("add-generic-password", stdin)
            self.assertIn("agenthub", stdin)
        else:
            self.assertTrue(argv.startswith("store "), argv)
            self.assertIn("agenthub", argv)
        os.environ["FAKE_KEY"] = "sk-abc"
        self.assertEqual(m.keychain_get("deepseek"), "sk-abc")

    def test_provider_ls_json_has_key_flag(self):
        m = self.hub()
        out = run(m, "provider", "ls", "--json")
        import json
        rows = {r["id"]: r for r in json.loads(out)}
        self.assertTrue(rows["deepseek"]["has_key"])   # fake security 有 key
        self.assertTrue(rows["claude"]["has_key"])     # 不需要 key

    # ---- 连接测试的错误翻译 ----
    def test_translate(self):
        m = self.hub()
        self.assertIn("连接正常", m.translate_test(200, ""))
        self.assertIn("404", m.translate_test(404, ""))
        self.assertIn("认证失败", m.translate_test(401, ""))
        self.assertIn("429", m.translate_test(429, ""))
        self.assertIn("连不上", m.translate_test(0, "", "dns error"))
        self.assertIn("503", m.translate_test(503, ""))

    def test_provider_test_uses_stdin_not_argv(self):
        m = self.hub()
        os.environ.update(FAKE_CURL_CODE="200", FAKE_CURL_BODY="{}")
        msg = m.provider_test("deepseek")
        self.assertIn("连接正常", msg)
        argv = (self.tmp / "curl.argv").read_text()
        stdin = (self.tmp / "curl.stdin").read_text()
        self.assertNotIn("sk-test-123", argv)   # key 不在 curl 命令行
        self.assertIn("sk-test-123", stdin)     # key 经 -K -（stdin）传入

    def test_provider_test_401(self):
        m = self.hub()
        os.environ.update(FAKE_CURL_CODE="401", FAKE_CURL_BODY='{"error":"bad key"}')
        self.assertIn("认证失败", m.provider_test("deepseek"))


if __name__ == "__main__":
    unittest.main()
