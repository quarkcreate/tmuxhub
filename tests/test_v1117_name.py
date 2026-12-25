"""1.1.17 新建会话中文名：后端 add label/校验/顺序 + 前端静态检查。"""
import json
import os
import unittest

import util


class AgentAddNameTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        self.p = self.ui.HOME / "agents.json"
        self.p.write_text(json.dumps({"boss": None, "agents": {}}))
        self.calls = []
        self.label_at_up = None
        self.add_fail = False
        self.up_fail = ""
        self.ui.sh = self.fake_sh

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def fake_sh(self, *args, **kwargs):
        self.calls.append(list(args))
        if len(args) > 1 and args[1] == "add":
            name = args[2]
            if self.add_fail:
                return "名字只能用字母、数字、下划线、点、横线，1–32 个字符（模拟失败）"
            d = json.loads(self.p.read_text())
            if name in d["agents"]:
                return f"{name} 已存在"
            d["agents"][name] = {"kind": "claude", "provider": "claude", "cwd": str(self.tmp)}
            self.p.write_text(json.dumps(d, ensure_ascii=False))
            return f"已登记 {name}（claude）。hub up {name} 启动"
        if len(args) > 1 and args[1] == "up":
            if self.up_fail == "raise":
                raise RuntimeError("模拟启动异常")
            d = json.loads(self.p.read_text())
            self.label_at_up = (d["agents"].get(args[2]) or {}).get("label")
            if self.up_fail:
                return self.up_fail.replace("{name}", args[2])
            return f"{args[2]}: 已启动"
        return ""

    def test_label_written_after_add_before_up(self):
        msg = self.ui.action({"act": "add", "name": "pm2", "label": "pm新", "provider": "claude"})
        self.assertFalse(msg.startswith("出错："), msg)
        self.assertEqual([c[1] for c in self.calls], ["add", "up"])
        self.assertEqual(self.label_at_up, "pm新")
        d = json.loads(self.p.read_text())
        self.assertEqual(d["agents"]["pm2"]["label"], "pm新")

    def test_ascii_name_without_label_writes_no_label(self):
        msg = self.ui.action({"act": "add", "name": "writer", "provider": "claude"})
        self.assertFalse(msg.startswith("出错："), msg)
        self.assertIsNone(self.label_at_up)
        self.assertNotIn("label", json.loads(self.p.read_text())["agents"]["writer"])

    def test_invalid_name_and_label_rejected_before_sh(self):
        cases = [
            ({"act": "add", "name": "bad name", "provider": "claude"}, "名字"),
            ({"act": "add", "name": "ok1", "label": "一" * 21, "provider": "claude"}, "20"),
            ({"act": "add", "name": "ok1", "label": "a\nb", "provider": "claude"}, "控制字符"),
        ]
        for d, key in cases:
            with self.subTest(d=d):
                msg = self.ui.action(d)
                self.assertTrue(msg.startswith("出错："), msg)
                self.assertIn(key, msg)
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(self.p.read_text())["agents"], {})

    def test_duplicate_name_and_add_failure_do_not_touch_existing_label(self):
        d = json.loads(self.p.read_text())
        d["agents"]["pm2"] = {"kind": "claude", "provider": "claude", "cwd": str(self.tmp),
                              "label": "旧名字"}
        self.p.write_text(json.dumps(d, ensure_ascii=False))
        msg = self.ui.action({"act": "add", "name": "pm2", "label": "新名字", "provider": "claude"})
        self.assertTrue(msg.startswith("出错："), msg)
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads(self.p.read_text())["agents"]["pm2"]["label"], "旧名字")
        self.add_fail = True
        msg2 = self.ui.action({"act": "add", "name": "pm3", "label": "新名字", "provider": "claude"})
        self.assertTrue(msg2.startswith("出错："), msg2)
        self.assertEqual([c[1] for c in self.calls], ["add"])
        self.assertEqual(json.loads(self.p.read_text())["agents"]["pm2"]["label"], "旧名字")
        self.assertNotIn("pm3", json.loads(self.p.read_text())["agents"])

    def test_up_failure_or_exception_keeps_created_but_not_started_message(self):
        for name, mode, key in [
            ("upfail1", "upfail1: 额度尚未恢复，跳过启动", "跳过启动"),
            ("upfail2", "raise", "模拟启动异常"),
        ]:
            with self.subTest(name=name):
                self.up_fail = mode
                msg = self.ui.action({"act": "add", "name": name, "label": "新会话" + name[-1],
                                      "provider": "claude"})
                self.assertFalse(msg.startswith("出错："), msg)
                self.assertIn("会话已创建，但没启动起来：", msg)
                self.assertIn(key, msg)
                self.assertIn(name, json.loads(self.p.read_text())["agents"])

    def test_start_failure_check_ignores_session_name_only(self):
        for name, up_out, failed in [
            ("fail-test", "已启动 fail-test", False),
            ("a", "a: failed to start", True),      # 短名字不能把 failed 拆坏
            ("error1", "error1: 启动失败", True),
        ]:
            with self.subTest(name=name):
                self.up_fail = up_out
                msg = self.ui.action({"act": "add", "name": name, "provider": "claude"})
                self.assertEqual("会话已创建，但没启动起来：" in msg, failed, msg)


class NameDialogSourceTest(unittest.TestCase):
    def test_dialog_has_chinese_name_base_field_and_red_errors(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn('id="aNameErr"', html)
        self.assertIn('id="aBaseRow"', html)
        self.assertIn('id="aBase"', html)
        self.assertIn('id="aBaseErr"', html)
        self.assertIn('id="aProviderErr"', html)
        self.assertIn('id="aKeyErr"', html)
        self.assertIn('id="aLaunchErr"', html)
        self.assertIn('id="aCreateBtn"', html)
        self.assertIn(".field-err { color: var(--quota);", html)
        self.assertIn("function suggestAgentName(raw, agents)", html)
        self.assertIn("agentNeedsLabel(raw)", html)
        # 后端 add label 写入在 add 成功之后、up 之前
        py = (util.ROOT / "ui.py").read_text()
        seg = py[py.index('if act == "add":'):py.index('if act == "setkey":')]
        self.assertLess(seg.index('if "已登记" not in out'), seg.index("set_label(name, label)"))
        self.assertLess(seg.index("set_label(name, label)"), seg.index('sh(HUB, "up", name'))


if __name__ == "__main__":
    unittest.main()
