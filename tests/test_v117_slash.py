"""1.1.7 斜杠命令候选：厂商选择、自定义文件名、技能、缓存、口令。"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import util


class SlashTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.home = self.tmp / "fakehome"
        self.cwd = self.home / "proj"
        self.cwd.mkdir(parents=True)
        for k, v in env.items():
            os.environ[k] = str(v)
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.home)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp)
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "c", "agents": {
                "c": {"kind": "claude", "cwd": str(self.cwd)},
                "x": {"kind": "codex", "cwd": str(self.cwd)},
                "a": {"kind": "agy", "cwd": str(self.cwd)}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui._SLASH_CACHE.update({"ts": 0, "key": None, "items": [], "verified": {}})

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_provider_lists_selected(self):
        c, cv = self.ui.slash_commands("c")
        x, _ = self.ui.slash_commands("x")
        a, _ = self.ui.slash_commands("a")
        self.assertIn("2.1.352", cv["claude"])
        self.assertIn("/compact", {i["cmd"] for i in c})
        xc = {i["cmd"]: i for i in x}
        self.assertEqual(len(x), 59)
        for cmd in ("/theme", "/pets", "/mcp", "/plugins", "/logout", "/exit",
                    "/feedback", "/ps", "/stop", "/clear", "/subagents"):
            self.assertIn(cmd, xc)
        self.assertNotIn("/quit", xc)
        self.assertEqual(
            {cmd: xc[cmd]["danger"] for cmd in ("/new", "/delete", "/clear", "/exit", "/logout")},
            {"/new": "clear", "/delete": "clear", "/clear": "clear", "/exit": "exit", "/logout": "logout"},
        )
        self.assertIn("/clear", {i["cmd"] for i in a})
        self.assertNotIn("/new", {i["cmd"] for i in c})
        self.assertEqual(next(i for i in a if i["cmd"] == "/detach")["danger"], "detach")

    def test_custom_commands_and_skills_by_filename_only(self):
        base = self.home / ".claude" / "commands"
        (base / "deep").mkdir(parents=True)
        (base / "deep" / "review.md").write_text("this content must never be parsed")
        (base / "top.md").write_text("x")
        bad = self.cwd / ".claude" / "commands" / "bad name.md"
        bad.parent.mkdir(parents=True)
        bad.write_text("x")
        skills = self.home / ".claude" / "skills" / "my-skill"
        skills.mkdir(parents=True)
        items, _ = self.ui.slash_commands("c")
        cmds = {i["cmd"] for i in items}
        self.assertIn("/deep:review", cmds)
        self.assertIn("/top", cmds)
        self.assertNotIn("/bad name", cmds)
        self.assertIn("/my-skill", cmds)
        self.assertEqual(next(i for i in items if i["cmd"] == "/my-skill")["tag"], "技能")

    def test_cache_expires_only_when_cleared_or_30s(self):
        base = self.home / ".claude" / "commands"
        base.mkdir(parents=True)
        (base / "one.md").write_text("x")
        a, _ = self.ui.slash_commands("c")
        self.assertIn("/one", {i["cmd"] for i in a})
        (base / "two.md").write_text("x")
        b, _ = self.ui.slash_commands("c")
        self.assertNotIn("/two", {i["cmd"] for i in b})  # 30 秒缓存内
        self.ui._SLASH_CACHE.update({"ts": 0, "key": None})
        c, _ = self.ui.slash_commands("c")
        self.assertIn("/two", {i["cmd"] for i in c})

    def test_slash_endpoint_requires_token(self):
        self.ui.TOKEN = "slash-token"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/api/slash?name=c"
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(url, timeout=3)
            self.assertEqual(e.exception.code, 403)
        finally:
            srv.shutdown(); srv.server_close(); th.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
