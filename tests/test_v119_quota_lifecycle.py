"""1.1.9 quota-cycle retention and standalone auto-resume preference."""
import json
import unittest
from pathlib import Path

import util


class QuotaLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.root, _ = util.isolated_env()
        self.q = util.load_module(util.ROOT / "hubquota.py", {})
        self.state = self.root / "state"
        self.name = "worker"
        self.error = "⚠ Individual quota reached. Resets in 4h."
        self.clean_prompt = "previous answer\nnormal output\n❯ "

    def tearDown(self):
        util.safe_rmtree(self.root)

    def create_cycle(self, now=1000, auto_resume=True):
        result = self.q.quota_status("agy", self.error, self.state, self.name, now=now)
        self.assertTrue(result["quota"])
        if not auto_resume:
            self.assertTrue(self.q.set_auto_resume(self.state, self.name, False))
        return self.q._quota_path(self.state, self.name)

    def test_blank_short_clear_and_restart_screens_keep_cycle(self):
        path = self.create_cycle()
        for screen in ("", "❯ ", "Antigravity CLI", "Antigravity CLI\nStarting session…",
                       "Antigravity CLI\nSign in with Google to continue\n❯ "):
            with self.subTest(screen=screen):
                self.q.quota_status("agy", screen, self.state, self.name, now=1200)
                self.assertTrue(path.exists())

    def test_normal_input_prompt_without_error_clears_cycle(self):
        path = self.create_cycle()
        result = self.q.quota_status("agy", self.clean_prompt, self.state, self.name, now=1200)
        self.assertFalse(result["quota"])
        self.assertFalse(path.exists())

    def test_framed_empty_cli_input_box_is_a_real_prompt(self):
        path = self.create_cycle()
        self.q.quota_status("agy", "──────\n❯ \n──────", self.state, self.name, now=1200)
        self.assertFalse(path.exists())

    def test_auto_resume_preference_survives_cycle_clear_and_new_cycle(self):
        path = self.create_cycle(auto_resume=False)
        self.q.quota_status("agy", self.clean_prompt, self.state, self.name, now=1200)
        self.assertFalse(path.exists())
        prefs = self.q._prefs_path(self.state, self.name)
        self.assertFalse(json.loads(prefs.read_text())["auto_resume"])
        self.assertFalse(self.q.auto_resume_enabled(self.state, self.name))
        self.q.quota_status("agy", self.error, self.state, self.name, now=1300)
        self.assertIs(self.q.quota_info(self.state, self.name)["auto_resume"], False)

    def test_legacy_auto_resume_field_is_read_and_migrated_before_clear(self):
        path = self.create_cycle()
        data = json.loads(path.read_text())
        data["auto_resume"] = False
        path.write_text(json.dumps(data))
        self.assertFalse(self.q.auto_resume_enabled(self.state, self.name))
        self.q.quota_status("agy", self.clean_prompt, self.state, self.name, now=1200)
        self.assertFalse(path.exists())
        self.assertFalse(json.loads(self.q._prefs_path(self.state, self.name).read_text())["auto_resume"])

    def test_family_filtering_still_ignores_other_family_and_keeps_same_family_blocked(self):
        self.q.quota_status("agy", self.error, self.state, self.name, now=1000, family="gemini")
        self.assertFalse(self.q.quota_status("agy", self.error, self.state, self.name,
                                             now=1001, family="claude")["quota"])
        self.assertTrue(self.q.quota_status("agy", self.error, self.state, self.name,
                                            now=1002, family="gemini")["quota"])


if __name__ == "__main__":
    unittest.main()
