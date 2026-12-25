"""三个小毛病：未启动/运行中会话标记；终端屏幕原样返回。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

import util


class V1119SmallTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="home195-"))
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        (self.tmp / "state").mkdir()
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "a", "agents": {
                "a": {"kind": "claude", "cwd": str(self.home), "session_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"},
                "b": {"kind": "codex", "cwd": str(self.home), "session_id": None},
            }}))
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

    def test_screen_text_is_never_rewritten(self):
        src = (util.ROOT / "ui.py").read_text(encoding="utf-8")
        self.assertIn('"text": screen(nm)', src)

    def test_never_started_vs_started_markers(self):
        a = {"kind": "claude", "session_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
        self.assertFalse(self.ui._agent_started("a", a, has_transcript=False))
        d = self.ui.conversation("a")
        self.assertFalse(d["available"])
        self.assertIs(d["started"], False)
        # 运行标记/启动文件/transcript 任一存在都算启动过（运行中暂时没记录不能误判）
        (self.tmp / "state" / "a.launch.json").write_text("{}")
        self.assertTrue(self.ui._agent_started("a", a, has_transcript=False))
        self.assertIs(self.ui.conversation("a")["started"], True)
        # 非 claude 外壳拿到 session_id 说明回填过会话
        b = {"kind": "codex", "session_id": "abc"}
        self.assertTrue(self.ui._agent_started("b", b, has_transcript=False))


if __name__ == "__main__":
    unittest.main()
