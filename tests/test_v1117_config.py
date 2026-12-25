"""1.1.17 P0：claude-shell 厂商独立 CLAUDE_CONFIG_DIR、模型切换不污染全局 settings、老会话迁移。"""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ClaudeConfigIsolationTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.work = self.tmp / "work"
        self.work.mkdir()
        gdir = self.home / ".claude"
        gdir.mkdir()
        self.global_settings = {
            "model": "global-model",
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "rm-guard"}]}]},
            "statusLine": {"type": "command", "command": "echo status"},
            "theme": "dark",
            "env": {"ANTHROPIC_AUTH_TOKEN": "secret"},
            "apiKeyHelper": "cat ~/.claude/.credentials.json",
        }
        (gdir / "settings.json").write_text(json.dumps(self.global_settings, ensure_ascii=False))
        (gdir / ".credentials.json").write_text('{"token":"secret"}')
        (self.home / ".claude.json").write_text('{"oauthAccount":{"secret":"x"}}')
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ["HOME"] = str(self.home)
        self.h = util.load_module(util.ROOT / "hub", env)
        run(self.h, "add", "c", "claude", "--cwd", str(self.work))
        run(self.h, "add", "o", "ollama", "--cwd", str(self.work))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def _new_env_body(self, fn):
        state = self.tmp / "state"
        before = set(state.glob("env-*.sh")) if state.exists() else set()
        fn()
        after = set(state.glob("env-*.sh")) if state.exists() else set()
        files = sorted(after - before)
        return "\n".join(p.read_text() for p in files), files

    def test_ollama_gets_private_config_dir_and_claude_does_not(self):
        agents = self.h.reg()["agents"]
        body, _ = self._new_env_body(lambda: self.h.build_launch("o", agents["o"]))
        vendor = self.home / ".claude-agenthub-ollama"
        self.assertIn("CLAUDE_CONFIG_DIR", body)
        self.assertIn(str(vendor), body)
        self.assertNotIn("/.claude-ollama", body)
        st = json.loads((vendor / "settings.json").read_text())
        self.assertNotIn("model", st)
        self.assertNotIn("env", st)
        self.assertNotIn("apiKeyHelper", st)
        self.assertNotIn("secret", json.dumps(st))
        self.assertEqual(st["hooks"], self.global_settings["hooks"])
        self.assertEqual(st["statusLine"], self.global_settings["statusLine"])
        self.assertEqual(st["theme"], "dark")
        self.assertFalse((vendor / ".credentials.json").exists())
        conf = json.loads((vendor / ".claude.json").read_text())
        self.assertTrue(conf.get("hasCompletedOnboarding"))
        trust = [v.get("hasTrustDialogAccepted") for v in (conf.get("projects") or {}).values()]
        self.assertTrue(trust and all(trust))
        # 全局设置原样保留
        self.assertEqual(json.loads((self.home / ".claude" / "settings.json").read_text())["model"],
                         "global-model")
        self.assertTrue((self.home / ".claude" / ".credentials.json").exists())
        # 官方 claude 不加 CLAUDE_CONFIG_DIR
        body_c, _ = self._new_env_body(lambda: self.h.build_launch("c", agents["c"]))
        self.assertNotIn("CLAUDE_CONFIG_DIR", body_c)
        # 其他 claude-shell 厂商目录按 provider id 命名
        ds = self.h.claude_config_dir_for_provider(self.h.provider_by_id("deepseek"))
        self.assertEqual(ds.name, ".claude-agenthub-deepseek")

    def test_claude_started_and_ui_transcript_follow_actual_config_dir(self):
        agents = self.h.reg()["agents"]
        sid_o, sid_c = agents["o"]["session_id"], agents["c"]["session_id"]
        vendor = self.home / ".claude-agenthub-ollama"
        p = vendor / "projects" / "-work-proj" / f"{sid_o}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"type": "user", "message": {"content": "你好"}}) + "\n" +
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "在的"}]}}) + "\n")
        self.assertTrue(self.h.claude_started(sid_o, agents["o"]))
        self.assertFalse(self.h.claude_started(sid_o, agents["c"]))
        self.assertIn("claude --resume", self.h.start_cmd("o", agents["o"]))
        self.assertIn("--session-id", self.h.start_cmd("c", agents["c"]))
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        conv = ui.conversation("o", 10)
        self.assertTrue(conv["available"], conv)
        self.assertEqual([m["kind"] for m in conv["messages"]], ["me", "ai"])

    def test_model_switch_claude_keeps_global_settings_model_unchanged(self):
        self.h.pane_pids = lambda: {"c": 1}
        self.h.cli_running = lambda n, p=None: True
        self.h.detect_status = lambda n, a, p=None: ("idle", "", "")
        calls = []
        self.h._restart_with = lambda name, a, old=None, **kw: calls.append(
            (name, a.get("provider"), a.get("model"), old))
        run(self.h, "model", "c", "--model", "opus")
        a = self.h.reg()["agents"]["c"]
        self.assertEqual((a["provider"], a["model"]), ("claude", "opus"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(a["model_history"][-1]["mode"], "restart")
        self.assertEqual(self.h.inbox_read("c"), [])
        self.assertEqual(json.loads((self.home / ".claude" / "settings.json").read_text())["model"],
                         "global-model")

    def test_migrate_copies_legacy_transcripts_idempotently_without_removing_source(self):
        agents = self.h.reg()["agents"]
        sid = agents["o"]["session_id"]
        src_proj = self.home / ".claude" / "projects" / "-Users-x-work"
        src_file = src_proj / f"{sid}.jsonl"
        src_dir = src_proj / sid
        src_dir.mkdir(parents=True, exist_ok=True)
        src_file.write_text('{"type":"user","message":{"content":"old"}}\n')
        (src_dir / "sub.jsonl").write_text("sub\n")
        run(self.h, "migrate")
        vendor = self.home / ".claude-agenthub-ollama"
        dst_file = vendor / "projects" / "-Users-x-work" / f"{sid}.jsonl"
        dst_sub = vendor / "projects" / "-Users-x-work" / sid / "sub.jsonl"
        self.assertTrue(dst_file.is_file())
        self.assertTrue(dst_sub.is_file())
        self.assertEqual(dst_file.read_text(), src_file.read_text())
        self.assertEqual(dst_sub.read_text(), "sub\n")
        self.assertTrue(src_file.is_file() and (src_dir / "sub.jsonl").is_file())
        # 迁移后目标追加了新对话，再次 migrate 不得用旧原件覆盖；子目录只补缺文件
        dst_file.write_text(dst_file.read_text() + '{"type":"assistant","message":{"content":"new"}}\n')
        dst_sub.write_text("changed-target\n")
        (src_dir / "extra.jsonl").write_text("extra\n")
        out = run(self.h, "migrate")
        self.assertIn("已存在，跳过", out)
        self.assertIn('"content":"new"', dst_file.read_text())
        self.assertEqual(dst_sub.read_text(), "changed-target\n")
        self.assertEqual((dst_sub.parent / "extra.jsonl").read_text(), "extra\n")
        self.assertTrue(src_file.is_file() and (src_dir / "sub.jsonl").is_file())
        out2 = run(self.h, "doctor", "--fix")
        self.assertIn("已存在，跳过", out2)
        self.assertIn('"content":"new"', dst_file.read_text())

    def test_start_cmd_migrates_missing_transcript_before_resume_choice(self):
        agents = self.h.reg()["agents"]
        sid = agents["o"]["session_id"]
        src_proj = self.home / ".claude" / "projects" / "-old-proj"
        src_file = src_proj / f"{sid}.jsonl"
        src_proj.mkdir(parents=True, exist_ok=True)
        src_file.write_text('{"type":"user","message":{"content":"legacy"}}\n')
        vendor = self.home / ".claude-agenthub-ollama"
        self.assertFalse((vendor / "projects" / "-old-proj" / f"{sid}.jsonl").exists())
        cmd = self.h.start_cmd("o", agents["o"])
        self.assertIn("claude --resume", cmd)
        self.assertNotIn("--session-id", cmd)
        dst = vendor / "projects" / "-old-proj" / f"{sid}.jsonl"
        self.assertTrue(dst.is_file())
        self.assertEqual(dst.read_text(), src_file.read_text())
        self.assertTrue(src_file.is_file())

    def test_doctor_flags_vendor_hooks_mismatch(self):
        vendor = self.home / ".claude-agenthub-ollama"
        vendor.mkdir(parents=True, exist_ok=True)
        (vendor / "settings.json").write_text(json.dumps({"hooks": {"Stop": []}}))
        problems = self.h.doctor_findings()
        self.assertTrue(any("厂商目录的钩子和主配置不一致" in p for p in problems), problems)
        (vendor / "settings.json").write_text(json.dumps({"hooks": self.global_settings["hooks"]}))
        problems2 = self.h.doctor_findings()
        self.assertFalse(any("厂商目录的钩子和主配置不一致" in p for p in problems2), problems2)


if __name__ == "__main__":
    unittest.main()
