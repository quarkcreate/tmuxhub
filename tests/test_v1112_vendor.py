"""1.1.12 厂商额度集中栏：vendor_state / vendor_snapshot 纯函数测试。"""
import unittest

import util

hv = util.load_module(util.ROOT / "hubvendor.py")


class VendorStateTest(unittest.TestCase):
    def test_boundaries_and_missing_never_zero(self):
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "used_pct": 80}]), "ok")
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "used_pct": 80.1}]), "warn")
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "used_pct": 100}]), "quota")
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "used_pct": None}]), "unknown")
        self.assertEqual(hv.vendor_state(windows=[]), "unknown")
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "remaining": 0}]), "quota")
        self.assertEqual(hv.vendor_state(windows=[{"name": "5h", "remaining": None}]), "unknown")
        self.assertEqual(hv.vendor_state(offline=True), "offline")
        self.assertEqual(hv.vendor_state(balance={"available": True, "remaining": 0, "allowance": 10}), "quota")
        self.assertEqual(hv.vendor_state(balance={"available": True, "remaining": 9, "allowance": 10}), "ok")
        self.assertEqual(hv.vendor_state(balance={"available": True, "remaining": 1, "allowance": 10}), "warn")
        self.assertEqual(hv.vendor_state(balance={"available": False, "reason": "x"}), "unknown")

    def test_codex_footer_parser(self):
        w = hv.parse_codex_footer("noise\n5h limit: 6% left · resets at 10:30 PM\nmore")
        self.assertEqual(len(w), 1)
        self.assertEqual((w[0]["name"], w[0]["used_pct"], w[0]["resets_at"]), ("5h", 94, "10:30 PM"))
        w2 = hv.parse_codex_footer("Weekly limit: 0% left · resets at Mon 9:00 AM")
        self.assertEqual((w2[0]["name"], w2[0]["used_pct"]), ("Weekly", 100))
        self.assertEqual(hv.parse_codex_footer("nothing here"), [])

    def test_snapshot_claude_latest_and_third_party_not_claude(self):
        rows = [
            {"name": "c1", "kind": "claude", "provider": "claude", "st": "idle", "running": True,
             "usage": {"status": {"available": True, "updated_ts": 100,
                                  "five_hour": {"used": 10, "resets_at": 1000},
                                  "seven_day": {"used": 20, "resets_at": 2000}}}},
            {"name": "c2", "kind": "claude", "provider": "claude", "st": "idle", "running": True,
             "usage": {"status": {"available": True, "updated_ts": 200,
                                  "five_hour": {"used": 30, "resets_at": 1001},
                                  "seven_day": {"used": 40, "resets_at": 2001}}}},
            {"name": "ds1", "kind": "claude", "provider": "deepseek", "st": "idle", "running": True,
             "usage": {"status": {"available": True, "updated_ts": 300, "five_hour": {"used": 99}},
                       "balance": {"available": True, "remaining": 12, "currency": "CNY"}}},
        ]
        snap = hv.vendor_snapshot({"agents": rows})
        self.assertEqual(set(snap), {"claude", "deepseek"})
        c = snap["claude"]
        self.assertEqual(c["sessions"], ["c1", "c2"])
        self.assertEqual([w["used_pct"] for w in c["windows"]], [30, 40])
        self.assertEqual(c["state"], "ok")
        self.assertEqual(c["source"], "状态条")
        self.assertEqual(snap["deepseek"]["state"], "ok")
        self.assertEqual(snap["deepseek"]["sessions"], ["ds1"])

    def test_snapshot_agy_families_and_codex_footer(self):
        rows = [
            {"name": "a1", "kind": "agy", "provider": "agy", "st": "idle", "running": True,
             "usage": {"subscription": {"available": True, "updated_ts": 10, "buckets": [
                 {"group": "Gemini", "window": "5h", "remaining": 66, "reset": 111},
                 {"group": "Claude", "window": "5h", "remaining": 90, "reset": 222}]}}},
            {"name": "x1", "kind": "codex", "provider": "codex", "st": "idle", "running": True,
             "usage": {"codex_footer": "5h limit: 6% left · resets at 10:30 PM"}},
        ]
        snap = hv.vendor_snapshot({"agents": rows})
        a = snap["agy"]
        self.assertEqual([(w["family"], w["used_pct"], w["resets_at"]) for w in a["windows"]],
                         [("gemini", 34, 111), ("claude", 10, 222)])
        self.assertEqual(a["state"], "ok")
        x = snap["codex"]
        self.assertEqual(x["state"], "warn")
        self.assertEqual(x["source"], "底栏")
        self.assertEqual(x["windows"][0]["resets_at"], "10:30 PM")
        self.assertEqual(snap["codex"]["sessions"], ["x1"])

    def test_snapshot_codex_unknown_no_network_and_stale(self):
        rows = [
            {"name": "x1", "kind": "codex", "provider": "codex", "st": "idle", "running": True,
             "usage": {"status": {"available": False}}},
            {"name": "c1", "kind": "claude", "provider": "claude", "st": "off", "running": False,
             "usage": {"status": {"available": True, "updated_ts": 1,
                                  "five_hour": {"used": 10}, "seven_day": {"used": None}}}},
        ]
        snap = hv.vendor_snapshot({"agents": rows}, now=10000)
        x = snap["codex"]
        self.assertEqual(x["state"], "unknown")
        self.assertIn("查不到", x["reason"])
        self.assertEqual(x["windows"], [])
        c = snap["claude"]
        self.assertTrue(c["stale"])
        self.assertEqual(c["windows"][1]["used_pct"], None)
        self.assertEqual(set(snap), {"codex", "claude"})

    def test_snapshot_balance_dedupe_and_no_zero(self):
        rows = [
            {"name": "o1", "kind": "claude", "provider": "ollama", "st": "idle", "running": True,
             "usage": {"balance": {"available": True, "remaining": 297.9, "allowance": 300, "currency": "USD"}}},
            {"name": "o2", "kind": "claude", "provider": "ollama", "st": "idle", "running": True,
             "usage": {"balance": {"available": True, "remaining": 297.9, "allowance": 300, "currency": "USD"}}},
            {"name": "q1", "kind": "claude", "provider": "qwen", "st": "idle", "running": True,
             "usage": {"balance": {"available": False, "reason": "该厂商没有查询余额的接口"}}},
        ]
        snap = hv.vendor_snapshot({"agents": rows})
        self.assertEqual(snap["ollama"]["sessions"], ["o1", "o2"])
        self.assertEqual(snap["ollama"]["state"], "ok")
        self.assertEqual(snap["ollama"]["balance"]["remaining"], 297.9)
        self.assertEqual(snap["qwen"]["state"], "unknown")
        self.assertNotIn("remaining", snap["qwen"].get("balance") or {})

    def test_install_sh_copies_all_loaded_modules(self):
        import ast
        import re

        install_text = (util.ROOT / "install.sh").read_text(encoding="utf-8")
        m = re.search(r"for f in ([^;]+); do", install_text, re.S)
        self.assertIsNotNone(m, "install.sh 中未找到复制清单")
        copied = set(m.group(1).split())
        local_py = {p.name: p.stem for p in util.ROOT.glob("*.py")}
        stem_to_name = {v: k for k, v in local_py.items()}

        needed = set()
        for entry in ("ui.py", "hub"):
            src = (util.ROOT / entry).read_text(encoding="utf-8")
            for mod_file in re.findall(r"_load_module\(\s*[\"']([^\"']+)[\"']", src):
                needed.add(mod_file)
            tree = ast.parse(src, filename=entry)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top in stem_to_name:
                            needed.add(stem_to_name[top])
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    if top in stem_to_name:
                        needed.add(stem_to_name[top])

        self.assertIn("hubvendor.py", needed)
        missing = sorted(needed - copied)
        self.assertEqual(missing, [], f"install.sh 漏复制模块: {missing}")


if __name__ == "__main__":
    unittest.main()
