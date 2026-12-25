"""会话记录看得全：往前读到够数、两份记录取最新、增量读取、加载更早。"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import util

SID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
CHROME = util.chrome_path()


def msg(i, typ="user"):
    return json.dumps({"type": typ, "message": {"content": f"消息{i}"}}, ensure_ascii=False) + "\n"


def tool(size):
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "content": "x" * size}]}}) + "\n"


class ConvHistoryTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="homeconv-"))
        self.tmp, env = util.isolated_env()
        self._old = {k: os.environ.get(k) for k in [*env, "HOME"]}
        os.environ.update(env)
        os.environ["HOME"] = str(self.home)
        self.main = self.write_dir(".claude")
        self.agent("claude", "claude")
        self.ui = util.load_module(util.ROOT / "ui.py", {
            "HUB_HOME": str(self.tmp), "AGENTHUB_ROOT": str(self.tmp), "HOME": str(self.home)})

    def tearDown(self):
        for k, v in self._old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        util.safe_rmtree(self.home)
        util.safe_rmtree(self.tmp)

    def write_dir(self, name):
        d = self.home / name / "projects" / "-x"
        d.mkdir(parents=True)
        return d / f"{SID}.jsonl"

    def agent(self, kind, provider):
        (self.tmp / "agents.json").write_text(json.dumps({"boss": "a", "agents": {"a": {
            "kind": kind, "provider": provider, "cwd": str(self.home), "session_id": SID}}}))

    def texts(self, limit=40):
        d = self.ui.conversation("a", limit)
        self.assertTrue(d["available"], d)
        return [m["text"] for m in d["messages"]], d["more"]

    def test_reads_past_large_tool_output(self):
        self.main.write_text("".join(msg(i) for i in range(50)) + tool(3_000_000) + msg(50))
        got, more = self.texts()
        self.assertEqual(got, [f"消息{i}" for i in range(11, 51)])
        self.assertTrue(more)
        got, more = self.texts(300)
        self.assertEqual(got, [f"消息{i}" for i in range(51)])
        self.assertFalse(more)

    def test_every_chunk_boundary(self):
        self.main.write_text("".join(msg(i) + (tool(150) if i % 3 == 0 else "") for i in range(20)))
        want = [f"消息{i}" for i in range(20)]
        for size in range(1, 400, 7):
            self.ui._CONV_CHUNK = size
            for first in (1, 5):
                self.ui._CONV_CACHE.clear()
                self.assertEqual(self.texts(first)[0], want[-first:], size)
                self.assertEqual(self.texts(100), (want, False), size)

    def test_append_partial_line_and_replace(self):
        self.main.write_text(msg(0) + msg(1))
        self.assertEqual(self.texts()[0], ["消息0", "消息1"])
        half = msg(2).encode()
        with open(self.main, "ab") as f:
            f.write(half[:25])
        self.assertEqual(self.texts()[0], ["消息0", "消息1"])
        with open(self.main, "ab") as f:
            f.write(half[25:-1])          # 完整但还没换行：看得到，且之后不重复
        self.assertEqual(self.texts()[0], ["消息0", "消息1", "消息2"])
        with open(self.main, "ab") as f:
            f.write(b"\n" + msg(3).encode())
        self.assertEqual(self.texts()[0], ["消息0", "消息1", "消息2", "消息3"])
        self.main.write_text("".join(msg(i) for i in range(90, 99)))   # 原地改写
        self.assertEqual(self.texts()[0], [f"消息{i}" for i in range(90, 99)])

    def test_newest_copy_wins(self):
        own = self.write_dir(".claude-agenthub-ollama")
        self.agent("ollama", "ollama")
        own.write_text(msg("旧副本"))
        self.main.write_text(msg("还在写"))
        os.utime(own, (1000, 1000))
        os.utime(self.main, (2000, 2000))
        self.assertEqual(self.texts()[0], ["消息还在写"])
        os.utime(own, (3000, 3000))
        self.assertEqual(self.texts()[0], ["消息旧副本"])
        os.utime(self.main, (3000, 3000))   # 一样新：用厂商自己的目录
        self.assertEqual(self.texts()[0], ["消息旧副本"])

    def test_official_claude_ignores_vendor_dir(self):
        own = self.write_dir(".claude-agenthub-ollama")
        own.write_text(msg("别家"))
        self.assertFalse(self.ui.conversation("a")["available"])

    def test_empty_file(self):
        self.main.write_text("")
        self.assertEqual(self.texts(), ([], False))

    def test_browser_load_earlier(self):
        if not shutil.which("node") or not CHROME.exists():
            self.skipTest("没有 node 或 Google Chrome")
        r = subprocess.run(["node", str(util.ROOT / "tests" / "browser" / "accept_conv.js")],
                           env=dict(os.environ, CHROME_BIN=str(CHROME)), capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
