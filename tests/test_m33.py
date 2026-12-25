import json
import os
import shutil
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class DetectTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_history_error_before_marker_ignored(self):
        text = ("旧输出 API Error: 400 invalid model old\n"
                "[hub] 启动标记 a\n"
                "正常输出 ok")
        self.assertEqual(self.h.hubmodel.detect(text, "a"), "")

    def test_error_after_marker_detected(self):
        text = "[hub] 启动标记 a\nAPI Error: 400 invalid model foo\n"
        self.assertIn("invalid model", self.h.hubmodel.detect(text, "a"))

    def test_only_last_marker(self):
        text = ("[hub] 启动标记 a\nAPI Error: 400 invalid model old\n"
                "[hub] 启动标记 a\n一切正常")
        self.assertEqual(self.h.hubmodel.detect(text, "a"), "")

    def test_plain_400_or_model_chatter_not_matched(self):
        text = "[hub] 启动标记 a\n这是 400 行输出，model 列表如下\n"
        self.assertEqual(self.h.hubmodel.detect(text, "a"), "")
        text = "[hub] 启动标记 a\nAPI Error: 400 bad request\n"
        self.assertEqual(self.h.hubmodel.detect(text, "a"), "")

    def test_unknown_model_forms(self):
        for tail in ("API Error: 404 model not found",
                     "invalid model: xxx",
                     "the model does not exist"):
            self.assertTrue(self.h.hubmodel.detect("[hub] 启动标记 a\n" + tail, "a"), tail)

    def test_launch_shell_has_marker(self):
        cmd = self.h.launch_shell("a", {"kind": "claude", "provider": "claude",
                                        "model": "x", "cwd": str(self.tmp), "session_id": "sid"})
        self.assertIn("[hub] 启动标记 a", cmd)
        os.environ["HUB_LANG"] = "en"
        try:
            cmd = self.h.launch_shell("a", {"kind": "claude", "provider": "claude",
                                            "model": "x", "cwd": str(self.tmp), "session_id": "sid"})
        finally:
            os.environ.pop("HUB_LANG", None)
        self.assertIn("[hub] start marker a", cmd)
        self.assertIn("[hub] a has exited; run hub up a to reopen it", cmd)
        for old in ("[hub] 启动标记 a", "[hub] start marker a"):  # 换语言前后开的会话都认
            self.assertTrue(self.h.hubmodel.detect(old + "\nAPI Error: 400 invalid model foo\n", "a"))
            self.assertFalse(self.h.hubmodel.detect("API Error: 400 invalid model foo\n" + old + "\nok", "a"))


class UIStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "a", "agents": {"a": {"kind": "claude", "provider": "claude",
                                           "model": "foo", "cwd": str(self.tmp), "session_id": "sid"}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp),
                                                         "AGENTHUB_ROOT": str(self.tmp)})
        self.ui.pane_pids = lambda: {"a": 1}
        self.ui.cli_running = lambda n, p=None: True

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def _state_agent(self):
        return next(a for a in self.ui.state()["agents"] if a["name"] == "a")

    def test_state_reports_model_error_after_launch(self):
        self.ui.screen = lambda n, hist=0, fresh=False: "[hub] 启动标记 a\nAPI Error: 400 invalid model foo\n"
        a = self._state_agent()
        self.assertIn("invalid model", a["model_error"])

    def test_state_ignores_history_error(self):
        self.ui.screen = lambda n, hist=0, fresh=False: "API Error: 400 invalid model old\n[hub] 启动标记 a\nok"
        self.assertEqual(self._state_agent()["model_error"], "")

    def test_mute_until_suppresses(self):
        d = json.loads((self.tmp / "agents.json").read_text())
        d["agents"]["a"]["model_error_mute_until"] = time.time() + 100
        (self.tmp / "agents.json").write_text(json.dumps(d))
        ui2 = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp),
                                                     "AGENTHUB_ROOT": str(self.tmp)})
        ui2.pane_pids = lambda: {"a": 1}
        ui2.cli_running = lambda n, p=None: True
        ui2.screen = lambda n, hist=0, fresh=False: "[hub] 启动标记 a\nAPI Error: 400 invalid model foo\n"
        a = next(x for x in ui2.state()["agents"] if x["name"] == "a")
        self.assertEqual(a["model_error"], "")


if __name__ == "__main__":
    unittest.main()
