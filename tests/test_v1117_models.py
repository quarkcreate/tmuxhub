"""1.1.17 claude 模型列表：明确版本 + 友好显示名 + 别名“自动”标注（读真实 providers.json）。"""
import contextlib
import io
import json
import unittest

import util

AUTO = "自动（跟随 Claude Code 默认）"
EXPLICIT = {
    "claude-opus-5-6": "Opus 5.6",
    "claude-sonnet-5-6": "Sonnet 5.6",
    "claude-opus-5-5": "Opus 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-haiku-5-5": "Haiku 5.5",
}
ALIASES = ["opus", "sonnet", "haiku"]


def _rows(models):
    out = []
    for m in models or []:
        if isinstance(m, dict):
            out.append((m.get("id") or m.get("model"), m.get("name") or m.get("label") or ""))
        else:
            out.append((m, m))
    return out


class ShippedClaudeModelsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((util.ROOT / "providers.json").read_text())
        self.claude = self.cfg["claude"]
        self.rows = _rows(self.claude["models"])
        self.ids = [i for i, _ in self.rows]
        self.names = dict(self.rows)

    def test_claude_lists_explicit_models_after_aliases(self):
        self.assertEqual(self.claude["default_model"], "opus")
        self.assertEqual(self.ids[:3], ALIASES)
        for mid in EXPLICIT:
            self.assertIn(mid, self.ids, mid)
        self.assertEqual(len(self.ids), len(set(self.ids)))
        self.assertIn("claude-opus-5-6", self.ids)
        self.assertIn("claude-sonnet-5-6", self.ids)

    def test_display_names_mapping(self):
        for mid, want in EXPLICIT.items():
            self.assertEqual(self.names.get(mid), want, mid)
        for alias in ALIASES:
            self.assertIn(AUTO, self.names.get(alias, ""), alias)
            self.assertTrue(self.names[alias].startswith(alias), alias)
        for mid, name in self.rows:
            self.assertTrue(name, mid)

    def test_hub_provider_ls_json_passes_model_rows(self):
        m = util.load_module(util.ROOT / "hub")
        m.keychain_get = lambda pid: ""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            m.cmd_provider(["ls", "--json"])
        rows = json.loads(buf.getvalue())
        claude = next(r for r in rows if r["id"] == "claude")
        got = _rows(claude["models"])
        self.assertEqual(dict(got), self.names)
        self.assertIn("claude-opus-5-6", [i for i, _ in got])

    def test_ui_models_endpoint_reads_shipped_claude_list(self):
        root, env = util.isolated_env()
        ui = util.load_module(util.ROOT / "ui.py", env)
        ui._models = {"t": 0, "v": {}}
        ui.sh = lambda *a, **k: ""
        ui.hubmodel.codex_models_cache = lambda: []
        def no_net(*a, **k):
            raise OSError("offline")
        orig_urlopen = ui.urllib.request.urlopen
        self.addCleanup(setattr, ui.urllib.request, "urlopen", orig_urlopen)
        ui.urllib.request.urlopen = no_net
        v = ui.models()
        self.assertEqual(v["claude"][:3], ALIASES)
        for mid in EXPLICIT:
            self.assertIn(mid, v["claude"])


if __name__ == "__main__":
    unittest.main()
