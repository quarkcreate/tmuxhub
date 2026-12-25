"""1.1.11：GPT（codex）加入默认厂商、建会话与 models 对齐。"""
import contextlib
import io
import os
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class CodexProviderTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def test_codex_provider_entry_and_add_by_provider(self):
        provs = self.h.load_providers()
        self.assertIn("codex", provs)
        p = provs["codex"]
        self.assertEqual((p["id"], p["kind"], p["needs_key"]), ("codex", "codex", False))
        self.assertIn("GPT", p["name"])
        self.assertIn("Codex", p["name"])
        self.assertTrue(p["default_model"])
        self.assertIn(p["default_model"], p["models"])
        self.assertIn("codex login", p["tips"])
        run(self.h, "add", "gpt", "--provider", "codex", "--cwd", str(self.work))
        a = self.h.reg()["agents"]["gpt"]
        self.assertEqual((a["kind"], a["provider"], a["model"]), ("codex", "codex", p["default_model"]))
        cmd = self.h.build_launch("gpt", a)
        self.assertIn("codex", cmd)
        self.assertIn("-s", cmd)

    def test_direct_codex_kind_maps_provider(self):
        run(self.h, "add", "legacy", "codex", "--cwd", str(self.work))
        a = self.h.reg()["agents"]["legacy"]
        self.assertEqual((a["kind"], a["provider"]), ("codex", "codex"))

    def test_detect_connections_does_not_error_with_codex_provider(self):
        out = self.h.detect_connections(which=lambda x: False, http_ok=lambda *a, **k: False,
                                        key_get=lambda x: None, home=self.tmp)
        self.assertIsInstance(out, dict)
        self.assertIn("items", out)
        self.assertTrue(out["recommend"])

    def test_ui_models_codex_branch(self):
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        old_sh, old_open = ui.sh, ui.urllib.request.urlopen
        ui.sh = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no agy"))
        ui.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))
        ui._models.update({"t": 0, "v": None})
        try:
            v = ui.models()
        finally:
            ui.sh, ui.urllib.request.urlopen = old_sh, old_open
        self.assertIn("gpt-6.3-astra", v["codex"])
        self.assertIn("gpt-6.2-astra", v["codex"])


if __name__ == "__main__":
    unittest.main()
