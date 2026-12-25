"""1.1.10 会话显示名（label）与标签条后端。"""
import contextlib
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import util


class LabelTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.MULTI = True
        self.ui.PROJECT = "alpha"
        self.ui.HOME = self.tmp / "projects" / "alpha"
        self.ui.HOME.mkdir(parents=True)
        (self.tmp / "projects.json").write_text(json.dumps(
            {"projects": {"alpha": {"name": "alpha", "dir": str(self.ui.HOME)}}}))
        self.agents_file = self.ui.HOME / "agents.json"
        self.agents_file.write_text(json.dumps({"boss": "a", "agents": {
            "a": {"kind": "claude", "provider": "claude", "cwd": str(self.tmp), "label": ""},
            "b": {"kind": "codex", "provider": "codex", "cwd": str(self.tmp)}}}, ensure_ascii=False))
        (self.ui.HOME / "tasks.json").write_text(json.dumps({"items": [
            {"id": 1, "title": "t", "owner": "a", "status": "进行中"}]}, ensure_ascii=False))
        (self.ui.HOME / "inbox").mkdir()
        (self.ui.HOME / "inbox" / "a.jsonl").write_text("queued\n")
        (self.ui.HOME / "state").mkdir()
        (self.ui.HOME / "state" / "a.json").write_text("{}")
        self.ui.TOKEN = "test-token"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.th.join(timeout=2)
        os.environ.clear(); os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def post(self, body, token="test-token"):
        h = {"Origin": "http://127.0.0.1", "Content-Type": "application/json"}
        if token is not None:
            h["X-UI-Token"] = token
        req = urllib.request.Request(self.base + "/api/label?project=alpha",
                                     data=json.dumps(body).encode(), method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                b = json.loads(e.read().decode())
            except ValueError:
                b = {}
            return e.code, b

    def test_write_clear_validation_and_untouched_files(self):
        others = [self.ui.HOME / "tasks.json", self.ui.HOME / "inbox" / "a.jsonl",
                  self.ui.HOME / "state" / "a.json"]
        before = {p: p.read_bytes() for p in others}
        code, j = self.post({"name": "a", "label": "  甲方造价  "})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"])
        self.assertEqual(j["label"], "甲方造价")
        saved = json.loads(self.agents_file.read_text())
        self.assertEqual(saved["agents"]["a"]["label"], "甲方造价")
        for p in others:
            self.assertEqual(p.read_bytes(), before[p], str(p))
        code, j = self.post({"name": "a", "label": ""})
        self.assertEqual(code, 200)
        self.assertNotIn("label", json.loads(self.agents_file.read_text())["agents"]["a"])
        for bad in ("一" * 21, "a\nb", "a\tb", "a\u200bb"):
            code, j = self.post({"name": "a", "label": bad})
            self.assertEqual(code, 400, (bad, j))
            self.assertFalse(j["ok"])
        code, j = self.post({"name": "a", "label": "一" * 20})
        self.assertEqual(code, 200, j)

    def test_duplicate_warn_but_save_and_missing_404(self):
        self.post({"name": "b", "label": "乙方"})
        code, j = self.post({"name": "a", "label": "乙方"})
        self.assertEqual(code, 200, j)
        self.assertIn("warn", j)
        self.assertIn("乙方", j["warn"])
        self.assertEqual(json.loads(self.agents_file.read_text())["agents"]["a"]["label"], "乙方")
        code, j = self.post({"name": "a", "label": "b"})
        self.assertEqual(code, 200)
        self.assertIn("warn", j)
        code, j = self.post({"name": "nope", "label": "x"})
        self.assertEqual(code, 404)

    def test_no_token_403(self):
        code, _ = self.post({"name": "a", "label": "x"}, token=None)
        self.assertEqual(code, 403)

    def test_state_and_sidebar_label_fields(self):
        self.ui.set_label("a", "甲方")
        self.ui.pane_pids = lambda: {}
        self.ui.cli_running = lambda *a, **k: False
        self.ui.status = lambda *a, **k: ("idle", "空闲")
        self.ui.queued_count = lambda n: 0
        self.ui.deliverd_running = lambda: True
        self.ui.backup_failure = lambda: None
        self.ui.hubconfig.panel_warning = lambda: ""
        st = self.ui.state()
        aa = next(x for x in st["agents"] if x["name"] == "a")
        bb = next(x for x in st["agents"] if x["name"] == "b")
        self.assertEqual(aa["label"], "甲方")
        self.assertEqual(aa["status_label"], "空闲")
        self.assertNotIn("label", bb)
        self.assertEqual(st["tasks"][0]["owner_label"], "甲方")
        side = self.ui._sidebar_project("alpha", {"title": "alpha"}, 0, True, with_agents=True)
        other = self.ui._sidebar_project("alpha", {"title": "alpha"}, 0, True, with_agents=False)
        self.assertEqual(other["agents"], [])  # 非当前项目不给整份会话，但名单要有：首页新建会话靠它查重
        self.assertEqual(other["names"], [{"name": a["name"], "label": a.get("label") or ""} for a in side["agents"]])
        self.assertTrue(any(x["label"] for x in other["names"]))
        sa = next(x for x in side["agents"] if x["name"] == "a")
        sb = next(x for x in side["agents"] if x["name"] == "b")
        self.assertEqual((sa["label"], sa["status_label"]), ("甲方", "空闲"))
        self.assertNotIn("label", sb)

    def test_hub_notification_name_and_rename_preserves_label(self):
        hh = self.tmp / "hubhome"
        hh.mkdir()
        (hh / "agents.json").write_text(json.dumps({"boss": "a", "agents": {
            "a": {"kind": "claude", "label": "甲方"}}}, ensure_ascii=False))
        (hh / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
        env = dict(os.environ, HUB_HOME=str(hh))
        hub = util.load_module(util.ROOT / "hub", env)
        hub.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
        self.assertEqual(hub._disp_name("a"), "甲方（a）")
        hub.cmd_rename(["a", "c"])
        saved = json.loads((hh / "agents.json").read_text())
        self.assertEqual(saved["agents"]["c"]["label"], "甲方")

    def test_label_requires_origin(self):
        before = self.agents_file.read_bytes()
        for origin in (None, "https://evil.example"):
            h = {"X-UI-Token": "test-token", "Content-Type": "application/json"}
            if origin:
                h["Origin"] = origin
            req = urllib.request.Request(self.base + "/api/label?project=alpha",
                                         data=json.dumps({"name": "a", "label": "x"}).encode(),
                                         method="POST", headers=h)
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(e.exception.code, 403)
        self.assertEqual(self.agents_file.read_bytes(), before)

    def test_hub_rename_warns_label_conflict_without_deleting_label(self):
        hh = self.tmp / "hubhome2"
        hh.mkdir()
        (hh / "agents.json").write_text(json.dumps({"boss": "a", "agents": {
            "a": {"kind": "claude"}, "b": {"kind": "codex", "label": "c"}}}, ensure_ascii=False))
        (hh / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
        env = dict(os.environ, HUB_HOME=str(hh))
        env.pop("HUB_PROJECT", None)
        hub = util.load_module(util.ROOT / "hub", env)
        hub.tmux = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": ""})()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            hub.cmd_rename(["a", "c"])
        out = buf.getvalue()
        self.assertIn("重名", out)
        self.assertIn("b", out)
        saved = json.loads((hh / "agents.json").read_text())
        self.assertEqual(saved["agents"]["b"]["label"], "c")
        self.assertIn("c", saved["agents"])
        self.assertNotIn("label", saved["agents"]["c"])


if __name__ == "__main__":
    unittest.main()
