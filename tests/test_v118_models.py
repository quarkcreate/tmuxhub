"""1.1.8 agy model enumeration and quota families (fake agy only)."""
import json
import os
import shutil
import stat
import subprocess
import unittest

import util


class AgyModelTests(unittest.TestCase):
    def setUp(self):
        self.root, self.env = util.isolated_env()
        self.old_path = os.environ.get("PATH", "")
        self.ui = util.load_module(util.ROOT / "ui.py", self.env)
        self.ui.HOME = self.root / "project"
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        self.output = ("Fetching models...\n"
                       "gemini-pro-orchestrator\tGemini Pro Orchestrator\n"
                       "claude-opus-5-5-thinking\tClaude Opus 5.5 Thinking\n"
                       "\nnot a model row\n")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.agy = self.bin / "agy"
        self.agy.write_text("#!/bin/sh\n[ \"$1\" = models ] || exit 2\nprintf 'Fetching models...\\n' >&2\nprintf 'gemini-pro-orchestrator\\tGemini Pro Orchestrator\\n'\nprintf 'claude-opus-5-5-thinking\\tClaude Opus 5.5 Thinking\\n'\n")
        self.agy.chmod(0o755)
        os.environ["PATH"] = str(self.bin) + os.pathsep + os.environ.get("PATH", "")
        self.assertEqual(shutil.which("agy"), str(self.agy))
        self.calls = []
        def checked_fake_agy():
            self.calls.append(("agy", "models"))
            out = subprocess.run([str(self.agy), "models"], capture_output=True, text=True, timeout=5)
            if out.returncode:
                raise RuntimeError(out.stderr or "fake agy failed")
            return out.stdout
        self.ui._agy_models_output = checked_fake_agy

    def tearDown(self):
        os.environ["PATH"] = self.old_path
        util.safe_rmtree(self.root)

    def test_parse_tabular_output_ignores_progress_and_bad_rows(self):
        rows = self.ui.parse_agy_models(self.output)
        self.assertEqual([x["id"] for x in rows],
                         ["gemini-pro-orchestrator", "claude-opus-5-5-thinking"])

    def test_query_is_cached_for_24_hours_and_force_refreshes(self):
        first = self.ui.agy_models(now=100000)
        again = self.ui.agy_models(now=100001)
        self.assertFalse(first["cached"])
        self.assertTrue(again["cached"])
        self.assertEqual(len(self.calls), 1)
        refreshed = self.ui.agy_models(force=True, now=100002)
        self.assertFalse(refreshed["cached"])
        self.assertEqual(len(self.calls), 2)
        cache_path = self.ui.HOME / "state" / "agy-models.json"
        data = json.loads(cache_path.read_text())
        self.assertEqual(data["updated_ts"], 100002)
        self.assertEqual(stat.S_IMODE(cache_path.stat().st_mode), 0o600)

    def test_empty_or_failed_output_keeps_manual_entry_available(self):
        self.ui._agy_models_output = lambda: "Fetching models...\n"
        result = self.ui.agy_models(now=100000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["models"], [])
        self.assertIn("手动", result["error"])


class AgyQuotaFamilyTests(unittest.TestCase):
    def setUp(self):
        self.root, _ = util.isolated_env()
        self.q = util.load_module(util.ROOT / "hubquota.py", {})
        self.text = "⚠ Individual quota reached. Resets in 4h."

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_model_families_ignore_different_family_but_keep_same_family_blocked(self):
        d = self.root / "state"
        self.assertTrue(self.q.quota_status("agy", self.text, d, "gem", 10,
                                             family="gemini")["quota"])
        self.assertTrue(self.q.quota_info(d, "gem", family="gemini"))
        self.assertFalse(self.q.quota_status("agy", self.text, d, "gem", 11,
                                              family="claude")["quota"])
        self.assertEqual(self.q.quota_info(d, "gem", family="claude"), {})
        self.assertTrue(self.q.quota_status("agy", self.text, d, "gem", 12,
                                             family="gemini")["quota"])
        self.q.quota_status("agy", "normal history\nordinary output\n❯ ", d, "gem", 13, family="claude")
        self.assertTrue(self.q.quota_status("agy", self.text, d, "gem", 14,
                                             family="claude")["quota"])

    def test_model_context_change_ignores_stale_quota_screen(self):
        d = self.root / "state-context"
        self.assertTrue(self.q.quota_status("agy", self.text, d, "c", 10,
                                             context="claude")["quota"])
        self.assertEqual(self.q.quota_info(d, "c", context="claude")["reset_at"], 10 + 4 * 3600)
        self.assertEqual(self.q.quota_info(d, "c", context="agy"), {})
        self.assertFalse(self.q.quota_status("agy", self.text, d, "c", 11,
                                              context="agy")["quota"])

    def test_model_name_validation(self):
        self.assertTrue(self.q.valid_model_name("claude-opus-5-5-thinking"))
        self.assertTrue(self.q.valid_model_name("gemini/model:v2"))
        self.assertFalse(self.q.valid_model_name("name with spaces"))
        self.assertFalse(self.q.valid_model_name("x" * 65))


class AgyQuotaAutoResumeStateTests(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_env()
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "agents.json").write_text(json.dumps({"boss": "worker", "agents": {
            "worker": {"kind": "agy", "provider": "agy", "model": "gemini-test"}
        }}))
        self.ui.pane_pids = lambda: {"worker": 123}
        self.ui.cli_running = lambda *args: True
        self.ui.status = lambda *args, **kwargs: ("quota", "额度用完")
        self.ui.provider_config = lambda *args: {
            "quota_by_model": True,
            "model_families": {"gemini": ["gemini-"], "claude": ["claude-"]},
        }
        self.ui.hubusage.query_balance = lambda *args, **kwargs: {"available": False}
        self.ui.hubmodel.detect = lambda *args, **kwargs: ""
        self.text = "⚠ Individual quota reached. Resets in 4h."
        self.ui.screen = lambda *args, **kwargs: self.text

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_disabled_clock_stays_disabled_in_refetched_state_when_family_hides_quota(self):
        sd = self.ui.HOME / "state"
        self.ui.hubquota.quota_status("agy", self.text, sd, "worker", family="claude")
        self.assertTrue(self.ui.hubquota.set_auto_resume(sd, "worker", False))
        # A model-family mismatch hides quota details; the user preference must remain visible.
        agent = self.ui.state()["agents"][0]
        self.assertIs(agent["quota_auto_resume"], False)


class ShippedProvidersTests(unittest.TestCase):
    """真实 providers.json：模型家族必须配在 agy 上（曾误配到 ollama 导致家族逻辑空转）。"""

    def test_agy_declares_model_families_and_others_do_not(self):
        cfg = json.loads((util.ROOT / "providers.json").read_text())
        agy = cfg["agy"]
        self.assertIs(agy.get("quota_by_model"), True)
        self.assertEqual(agy.get("model_families"),
                         {"gemini": ["gemini-"], "claude": ["claude-"]})
        for pid, prov in cfg.items():
            if pid in ("agy", "slash_commands") or not isinstance(prov, dict):
                continue
            self.assertFalse(prov.get("model_families"), pid)
            self.assertIsNot(prov.get("quota_by_model"), True, pid)


if __name__ == "__main__":
    unittest.main()
