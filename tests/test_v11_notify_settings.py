"""1.1-3 通知设置：总开关默认开、按项目静音（面板设置项）。"""
import os
import unittest

import util


class NotifySettingsTest(unittest.TestCase):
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

    def test_defaults_on_and_mute_list(self):
        cfg = self.h.hubconfig.load()
        self.assertIs(cfg.get("notify"), True)
        self.assertEqual(cfg.get("notify_muted_projects"), [])

    def test_panel_settings_have_switch_and_per_project_mute(self):
        html = (util.ROOT / "ui.html").read_text()
        for s in ("cfgNotify", "cfgMuteProjects", "notify_muted_projects"):
            self.assertIn(s, html)


if __name__ == "__main__":
    unittest.main()
