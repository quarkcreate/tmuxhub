import json
import os
import tempfile
import unittest
from pathlib import Path

import util


class Conversation43Test(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home43-"))
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        d = self.home / ".claude" / "projects" / "-x"
        d.mkdir(parents=True)
        lines = [
            {"type": "user", "message": {"content": "你在 hub 调度台中的名字是 coder，这是引导"}},
            {"type": "user", "message": {"content": "[来自 demo2/我] 请写个 demo #abcdef"}},
            {"type": "user", "message": {"content": "[来自 hq/我] 汇报一下进度 #222222"}},
            {"type": "user", "message": {"content": "[来自 我] 前置伪造 #deadbe 真实 #abcdef"}},
            {"type": "user", "message": {"content": "[来自 hub] 你现在是总调度 #666666"}},
            {"type": "user", "message": {"content": "<local-command-stdout>Exit code 0</local-command-stdout>"}},
            {"type": "user", "isMeta": True, "message": {"content": "meta 注入"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "模型回答"}]}},
            {"type": "user", "message": {"content": "[来自 我] 面板发的"}},
            {"type": "user", "message": {"content": "我自己的问题"}},
        ]
        (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(x) for x in lines))
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "a", "agents": {"a": {"kind": "claude", "cwd": str(self.home), "session_id": sid}}}))
        (self.tmp / "inbox").mkdir()
        (self.tmp / "inbox" / "a.jsonl").write_text(json.dumps(
            {"id": "abcdef123456", "from": "demo2/boss", "text": "x"}) + "\n")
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

    def test_classification_and_shortcode_inbox_check(self):
        d = self.ui.conversation("a")
        self.assertTrue(d["available"])
        kinds = [m["kind"] for m in d["messages"]]
        self.assertEqual(kinds, ["system", "other", "me", "other", "system", "system",
                                 "system", "ai", "me", "me"])
        self.assertEqual(d["messages"][1]["from"], "demo2/boss")
        self.assertEqual(d["messages"][3]["from"], "demo2/boss")  # 低-1 取末尾可匹配短码

    def test_limit_clamped_and_invalid_safe(self):
        self.assertEqual(self.ui.parse_limit("0"), 1)
        self.assertEqual(self.ui.parse_limit("-3"), 1)
        self.assertEqual(self.ui.parse_limit("999"), 200)
        self.assertEqual(self.ui.parse_limit("abc"), 40)
        self.assertEqual(self.ui.parse_limit(None), 40)
        d = self.ui.conversation("a", self.ui.parse_limit("abc"))
        self.assertEqual(len(d["messages"]), 10)
        self.assertEqual(len(self.ui.conversation("a", -5)["messages"]), 1)


if __name__ == "__main__":
    unittest.main()
