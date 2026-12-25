"""1.1-5 额度续跑设置：总开关默认开、面板显示 x 点自动恢复。"""
import os
import unittest

import util


class QuotaResumeSettingsTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_default_on_and_config_set(self):
        cfg = self.h.hubconfig.load()
        self.assertIs(cfg.get("quota_auto_resume"), True)
        self.h.cmd_config(["set", "quota_auto_resume", "false"])
        self.assertIs(self.h.hubconfig.load()["quota_auto_resume"], False)

    def test_panel_shows_reset_clock_and_switch(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn("cfgQuotaResume", html)
        self.assertIn("自动恢复", html)
        self.assertIn("quota_reset_at", (util.ROOT / "ui.py").read_text())


if __name__ == "__main__":
    unittest.main()
