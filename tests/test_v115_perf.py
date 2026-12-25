"""1.1.5-b: 对话缓存按 transcript 文件状态失效，不串项目。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

import util


class ConversationCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.TMPBASE, prefix="v115-"))
        self.home = self.tmp / "home"
        self.proj = self.tmp / "proj"
        self.trans = self.home / ".claude" / "projects" / "fake"
        self.trans.mkdir(parents=True)
        self.proj.mkdir()
        self.sid = "11111111-2222-3333-4444-555555555555"
        (self.proj / "agents.json").write_text(json.dumps(
            {"boss": "worker", "agents": {"worker": {"kind": "claude",
             "provider": "claude", "model": "x", "session_id": self.sid}}}))
        self.file = self.trans / f"{self.sid}.jsonl"
        self._write("第一条")
        self.saved = {k: os.environ.get(k) for k in ("HOME", "AGENTHUB_ROOT", "HUB_HOME")}
        os.environ["HOME"] = str(self.home)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp / "root")
        os.environ["HUB_HOME"] = str(self.proj)
        self.ui = util.load_module(util.ROOT / "ui.py")

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        util.safe_rmtree(self.tmp)

    def _write(self, *texts, append=False):
        rows = [{"type": "user", "message": {"content": [{"type": "text", "text": t}]}}
                for t in texts]
        mode = "a" if append else "w"
        with open(self.file, mode) as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def test_cache_invalidates_when_transcript_changes(self):
        a = self.ui.conversation("worker", 10)
        self.assertEqual([m["text"] for m in a["messages"]], ["第一条"])
        self._write("第二条", append=True)
        os.utime(self.file, None)
        b = self.ui.conversation("worker", 10)
        self.assertEqual([m["text"] for m in b["messages"]], ["第一条", "第二条"])

    def test_cache_is_per_name(self):
        # 加入另一个会话，使用另一个 transcript；不能复用上一个文件的内容
        other = "99999999-2222-3333-4444-555555555555"
        r = json.loads((self.proj / "agents.json").read_text())
        r["agents"]["other"] = {"kind": "claude", "provider": "claude", "model": "x", "session_id": other}
        (self.proj / "agents.json").write_text(json.dumps(r))
        self.file = self.trans / f"{other}.jsonl"
        self._write("别的内容")
        a = self.ui.conversation("worker", 10)
        b = self.ui.conversation("other", 10)
        self.assertEqual(a["messages"][-1]["text"], "第一条")
        self.assertEqual(b["messages"][-1]["text"], "别的内容")


if __name__ == "__main__":
    unittest.main()
