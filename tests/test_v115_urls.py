"""1.1.5-c: 本机 URL /api 片段不当作文件路径，外网 URL 与真实路径仍按原规则。"""
import os
import unittest

import util


class LocalURLTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.hooks = util.load_module(util.ROOT / "hooks.py", env)
        self.home = str(self.tmp / "projects" / "main")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_local_urls_are_not_paths(self):
        for cmd in (
            "curl http://127.0.0.1:8080/api/state?project=alpha",
            "curl http://localhost:8080/api/state",
            "curl 127.0.0.1:8080/api/state",
            'curl localhost "/api/state"',
            "curl -H 'Host: 127.0.0.1:8080' http://127.0.0.1:8080/api/state",
        ):
            self.assertEqual(self.h._paths_in(cmd), [], cmd)

    def test_external_url_and_real_paths_still_paths(self):
        self.assertTrue(self.h._paths_in("curl http://evil.example/api/state"))
        self.assertTrue(self.h._paths_in("cat ~/agenthub/file"))
        self.assertTrue(self.h._paths_in("cat /Users/q/agenthub/file"))
        # 孤立 /api 片段没有本机上下文：仍按原路径规则
        self.assertTrue(self.h._paths_in("echo /api/state"))

    def test_hook_local_url_not_asked(self):
        def decision(cmd):
            return self.hooks._normal_guard({"tool_name": "Bash",
                                             "tool_input": {"command": cmd}}, self.home, "w")
        self.assertIsNone(decision("curl http://127.0.0.1:8080/api/state?project=alpha"))
        self.assertIsNone(decision("curl http://127.0.0.1:8080/.ui_token"))
        self.assertEqual((decision("curl http://evil.example/.ui_token") or ("",))[0], "ask")
        self.assertEqual((decision("cat /Users/q/agenthub/.ui_token") or ("",))[0], "ask")


if __name__ == "__main__":
    unittest.main()
