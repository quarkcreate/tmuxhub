"""1.1.16：codex 模型缓存只读优先 + 深色模式/侧栏项目名/tag 样式。"""
import contextlib
import io
import json
import os
import unittest

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class CodexCacheTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.home = self.tmp / "home"
        self.home.mkdir()
        os.environ["HOME"] = str(self.home)
        self.cache = self.home / ".codex" / "models_cache.json"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def write_cache(self, data):
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(data if isinstance(data, str) else json.dumps(data),
                              encoding="utf-8")

    def test_hubmodel_parses_cache_and_filters_hidden_or_invalid(self):
        hm = util.load_module(util.ROOT / "hubmodel.py")
        self.assertEqual(hm.codex_models_cache(), [])
        self.write_cache({"models": [
            {"slug": "gpt-visible", "visibility": "list", "supported_in_api": True},
            {"slug": "gpt-hidden", "visibility": "hide"},
            {"slug": "gpt-no-visibility"},
            {"slug": "gpt-hidden2", "visibility": "hidden"},
            {"slug": "gpt-no-api", "supported_in_api": False},
            {"slug": "gpt-visible"},
            {"id": "gpt-id-only"},
            "gpt-string",
            {"display_name": "no slug"},
        ]})
        self.assertEqual(hm.codex_models_cache(),
                         ["gpt-visible", "gpt-no-visibility", "gpt-id-only", "gpt-string"])
        self.write_cache("{broken json")
        self.assertEqual(hm.codex_models_cache(), [])
        self.write_cache({"models": "bad"})
        self.assertEqual(hm.codex_models_cache(), [])

    def test_hub_provider_ls_prefers_cache_then_falls_back(self):
        self.write_cache({"models": [{"slug": "cached-a"}, {"slug": "cached-b"}]})
        h = util.load_module(util.ROOT / "hub", dict(os.environ))
        provs = h.load_providers()
        self.assertEqual(provs["codex"]["models"], ["cached-a", "cached-b"])
        rows = {r["id"]: r for r in json.loads(run(h, "provider", "ls", "--json"))}
        self.assertEqual(rows["codex"]["models"], ["cached-a", "cached-b"])
        self.cache.unlink()
        provs2 = h.load_providers()
        self.assertIn("gpt-6.3-astra", provs2["codex"]["models"])
        self.assertNotIn("cached-a", provs2["codex"]["models"])
        self.write_cache("{broken")
        self.assertIn("gpt-6.2-astra", h.load_providers()["codex"]["models"])

    def test_ui_models_prefers_cache_then_falls_back(self):
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        old_sh, old_open = ui.sh, ui.urllib.request.urlopen

        def throw(*a, **k):
            raise RuntimeError("offline")

        ui.sh, ui.urllib.request.urlopen = throw, throw
        try:
            self.write_cache({"models": [{"slug": "cached-a"}, {"slug": "cached-b"}]})
            ui._models.update({"t": 0, "v": None})
            self.assertEqual(ui.models()["codex"], ["cached-a", "cached-b"])
            self.cache.unlink()
            ui._models.update({"t": 0, "v": None})
            v = ui.models()["codex"]
            self.assertIn("gpt-6.3-astra", v)
            self.assertNotIn("cached-a", v)
            self.write_cache("[bad")
            ui._models.update({"t": 0, "v": None})
            self.assertIn("gpt-6.2-astra", ui.models()["codex"])
        finally:
            ui.sh, ui.urllib.request.urlopen = old_sh, old_open


class UIPolishSourceTest(unittest.TestCase):
    def test_dark_breadcrumb_and_initials_and_tag_outside_ellipsis(self):
        html = (util.ROOT / "ui.html").read_text(encoding="utf-8")
        # 深色覆盖必须排在浅色 .sbinitial.ptN 之后，才能生效
        light_idx = html.index(".sbinitial.pt5 { background: #fde9ee;")
        dark_idx = html.index("#crumb a { color: #8fb7ff; }")
        self.assertGreater(dark_idx, light_idx)
        dark = html[dark_idx:]
        for needle in (
            ".sbinitial, .sbinitial.pt0 { background: #2d3e58; color: #b4cdf2; }",
            ".sbinitial.pt1 { background: #263f2f; color: #b0ddbf; }",
            ".sbinitial.pt2 { background: #4a3722; color: #e8c195; }",
            ".sbinitial.pt3 { background: #382d50; color: #cdbce9; }",
            ".sbinitial.pt4 { background: #223f41; color: #b0dcde; }",
            ".sbinitial.pt5 { background: #4b2d38; color: #eab9c8; }",
        ):
            self.assertIn(needle, dark)
        # .sbtag 移出 .sbname 的溢出省略区域，长项目名不再截掉标签
        self.assertIn('<span class="sbnameline"><span class="sbname">'
                      '${esc(p.title || p.name)}</span>${tag}</span>', html)
        self.assertNotIn('${esc(p.title || p.name)}${tag}</span>', html)
        self.assertIn(".sbnameline { display: flex; align-items: center; min-width: 0; }", html)
        self.assertIn(".sbnameline .sbname { min-width: 0; flex: 0 1 auto; }", html)
        self.assertRegex(html, r"\.sbtag \{[^}]*flex: none; white-space: nowrap;")


if __name__ == "__main__":
    unittest.main()
