"""1.1.18 排队消息只读/取消接口：字段、权限、轻量、取消与投递并发。"""
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import util


class QueuedApiTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        self.env = env
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.MULTI = True
        self.ui.PROJECT = "alpha"
        self.root = self.tmp
        self.projects = {}
        for pname in ("hq", "alpha", "beta"):
            d = self.root / "projects" / pname
            d.mkdir(parents=True, exist_ok=True)
            self.projects[pname] = {"name": pname, "title": pname, "status": "active",
                                    "dir": str(d), "session": f"hub-{pname}"}
        (self.root / "projects.json").write_text(json.dumps({"projects": self.projects}, ensure_ascii=False))
        self.write_agents("hq", {"boss": "chief", "agents": {
            "chief": {"kind": "claude", "provider": "claude", "cwd": str(self.root)}}})
        self.write_agents("alpha", {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "provider": "claude", "cwd": str(self.root)},
            "worker": {"kind": "claude", "provider": "claude", "cwd": str(self.root)}}})
        self.write_agents("beta", {"boss": "beta-boss", "agents": {
            "beta-boss": {"kind": "claude", "provider": "claude", "cwd": str(self.root)}}})
        self.ui.HOME = self.root / "projects" / "alpha"
        self.ui.TOKEN = "test-token"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.th.join(timeout=2)
        os.environ.clear(); os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def write_agents(self, project, data):
        p = self.root / "projects" / project / "agents.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False))

    def write_inbox(self, project, name, entries):
        p = self.root / "projects" / project / "inbox" / f"{name}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w") as f:
            for e in entries:
                e = dict(e, via="hub")
                e["sig"] = self.ui.hubstate.hub_sig(self.ui.TOKEN, project, e)  # 和 hub 写入时一样
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return p

    def read_inbox(self, project, name):
        p = self.root / "projects" / project / "inbox" / f"{name}.jsonl"
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

    def get(self, path, token="test-token"):
        h = {}
        if token is not None:
            h["X-UI-Token"] = token
        req = urllib.request.Request(self.base + path, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                body = json.loads(body)
            except ValueError:
                pass
            return e.code, body

    def post(self, body, token="test-token", origin="http://127.0.0.1"):
        h = {"Content-Type": "application/json"}
        if origin is not None:
            h["Origin"] = origin
        if token is not None:
            h["X-UI-Token"] = token
        req = urllib.request.Request(self.base + "/api/act", data=json.dumps(body).encode(),
                                     method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                body = json.loads(body)
            except ValueError:
                pass
            return e.code, body

    def entry(self, eid, text, status="queued", **kw):
        e = {"id": eid, "from": "p1/boss", "to": "boss", "ts": "2026-12-23 10:00:00",
             "text": text, "status": status, "tries": 0, "read": False}
        e.update(kw)
        return e

    def test_queued_get_fields_order_filter_and_light(self):
        self.write_inbox("alpha", "boss", [
            self.entry("q1abcdef1234", "第一行\n第二行", last_error="load-buffer 失败: tmux #q1abc hubmsg-x"),
            self.entry("q2", "等确认", status="queued", sent_ts=1234.0, last_error="旧原因"),
            self.entry("q3", "正在发", status="sending"),
            self.entry("q4", "已送达", status="delivered"),
            self.entry("q5", "已取消", status="cancelled"),
            self.entry("q6", "失败", status="failed", last_error="出错"),
        ])
        code, j = self.get("/api/queued?project=alpha&name=boss")
        self.assertEqual(code, 200, j)
        self.assertEqual(j["project"], "alpha")
        self.assertEqual(j["name"], "boss")
        self.assertEqual(j["count"], 3)
        self.assertEqual([x["no"] for x in j["items"]], [1, 2, 3])
        self.assertEqual([x["id"] for x in j["items"]], ["q1abcdef1234", "q2", "q3"])
        self.assertEqual([x["status"] for x in j["items"]], ["queued", "sent_pending", "sending"])
        self.assertEqual([x["status_label"] for x in j["items"]], ["排队中", "已发出，等待送达", "正在发送"])
        first = j["items"][0]
        self.assertEqual(first["from"], "p1/boss")
        self.assertEqual(first["ts"], "2026-12-23 10:00:00")
        self.assertEqual(first["text"], "第一行\n第二行")
        self.assertNotIn("load-buffer", first["reason"])
        self.assertNotIn("tmux", first["reason"])
        self.assertNotIn("hubmsg", first["reason"])
        self.assertNotIn("#q1abc", first["reason"])
        self.assertNotIn("q1abcdef1234", first["reason"])
        self.assertTrue(first["reason"])
        self.assertEqual(j["items"][1]["reason"], "")
        # 粘贴了但回车没按成：要说清还没发出和原因
        self.write_inbox("beta", "beta-boss", [
            self.entry("st1", "卡住的", sent_ts=1234.0, input_pending=True, enter_stuck=True,
                       last_error="出现确认框，未补按回车")])
        _, js = self.get("/api/queued?project=beta&name=beta-boss")
        self.assertEqual(js["items"][0]["status"], "sent_pending")
        self.assertIn("还没发出", js["items"][0]["status_label"])
        self.assertIn("确认框", js["items"][0]["reason"])
        # 省略 name 默认项目总管
        code2, j2 = self.get("/api/queued?project=alpha")
        self.assertEqual(code2, 200)
        self.assertEqual(j2["count"], 3)
        # 项目隔离：beta 只能看到自己的消息
        self.write_inbox("beta", "beta-boss", [self.entry("b1", "beta 的消息")])
        code3, j3 = self.get("/api/queued?project=beta&name=beta-boss")
        self.assertEqual(code3, 200)
        self.assertEqual([x["text"] for x in j3["items"]], ["beta 的消息"])
        code4, j4 = self.get("/api/queued?project=hq&name=chief")
        self.assertEqual(code4, 200)
        self.assertEqual(j4["items"], [])
        # 空队列很轻：不抓屏、不启动进程、不做附件清理
        orig = (self.ui.screen, self.ui.sh, self.ui.tmux, self.ui.maybe_cleanup_attachments)
        def boom(*a, **k):
            raise AssertionError("无排队消息时不应有额外操作")
        self.ui.screen = self.ui.sh = self.ui.tmux = self.ui.maybe_cleanup_attachments = boom
        try:
            code5, j5 = self.get("/api/queued?project=alpha&name=worker")
            self.assertEqual(code5, 200, j5)
            self.assertEqual(j5["count"], 0)
            self.assertEqual(j5["items"], [])
        finally:
            (self.ui.screen, self.ui.sh, self.ui.tmux, self.ui.maybe_cleanup_attachments) = orig

    def test_queued_get_rejects_bad_session_project_and_auth(self):
        self.write_inbox("alpha", "boss", [self.entry("q1", "secret alpha")])
        self.write_inbox("beta", "beta-boss", [self.entry("b1", "secret beta")])
        for path, want in (
            ("/api/queued?project=alpha&name=nobody", 404),
            ("/api/queued?project=beta&name=boss", 404),          # 别的项目的会话
            ("/api/queued?project=beta&name=beta-boss", 200),
            ("/api/queued?project=alpha&name=../beta/beta-boss", 404),
            ("/api/queued?project=no-such&name=boss", 404),
        ):
            with self.subTest(path=path):
                code, j = self.get(path)
                self.assertEqual(code, want, j)
                if want == 404:
                    self.assertNotIn("secret", json.dumps(j, ensure_ascii=False))
        self.assertEqual(self.get("/api/queued?project=alpha&name=boss", token=None)[0], 403)
        self.assertEqual(self.get("/api/queued?project=alpha&name=boss", token="bad")[0], 403)

    def test_cancel_success_and_refusals_with_reasons(self):
        self.write_inbox("alpha", "boss", [
            self.entry("ok1", "可取消"),
            self.entry("send1", "正在发送", status="sending"),
            self.entry("sent1", "已发出", status="queued", sent_ts=999.0),
            self.entry("done1", "已送达", status="delivered"),
            self.entry("fail1", "失败", status="failed"),
        ])
        code, j = self.post({"act": "inbox_cancel", "project": "alpha", "name": "boss", "id": "ok1"})
        self.assertEqual(code, 200, j)
        self.assertTrue(j["ok"], j)
        self.assertIn("已取消", j["msg"])
        by = {e["id"]: e for e in self.read_inbox("alpha", "boss")}
        self.assertEqual(by["ok1"]["status"], "cancelled")
        self.assertTrue(by["ok1"].get("cancelled_ts"))
        for eid, phrase in (("send1", "正在发送"), ("sent1", "发出"), ("done1", "送达")):
            with self.subTest(eid=eid):
                code, j = self.post({"act": "inbox_cancel", "project": "alpha",
                                     "name": "boss", "id": eid})
                self.assertFalse(j["ok"], j)
                self.assertIn("取消不了", j["msg"])
                self.assertIn(phrase, j["msg"])
        by2 = {e["id"]: e for e in self.read_inbox("alpha", "boss")}
        self.assertEqual(by2["send1"]["status"], "sending")
        self.assertEqual(by2["sent1"]["status"], "queued")
        self.assertEqual(by2["done1"]["status"], "delivered")
        for eid, phrase in (("nosuch", "没有这条排队消息"), ("fail1", "取消不了")):
            code, j = self.post({"act": "inbox_cancel", "project": "alpha",
                                 "name": "boss", "id": eid})
            self.assertFalse(j["ok"], j)
            self.assertIn(phrase, j["msg"])
        # 不存在的会话 / 别的项目 / 未登录 / 缺 Origin
        code, j = self.post({"act": "inbox_cancel", "project": "alpha", "name": "nobody", "id": "ok1"})
        self.assertFalse(j["ok"], j)
        code, j = self.post({"act": "inbox_cancel", "project": "beta", "name": "beta-boss", "id": "ok1"})
        self.assertFalse(j["ok"], j)
        self.assertEqual(self.post({"act": "inbox_cancel", "project": "alpha", "name": "boss",
                                    "id": "ok1"}, token=None)[0], 403)
        self.assertEqual(self.post({"act": "inbox_cancel", "project": "alpha", "name": "boss",
                                    "id": "ok1"}, origin=None)[0], 403)
        # 取消后列表里消失
        code, j = self.get("/api/queued?project=alpha&name=boss")
        ids = [x["id"] for x in j["items"]]
        self.assertNotIn("ok1", ids)
        self.assertIn("send1", ids)
        self.assertIn("sent1", ids)

    def test_cancel_and_delivery_race_only_one_outcome(self):
        # 复用 hub 的 inbox 锁：要么取消成功且投递器没发出，要么取消失败且已发出
        env = dict(self.env)
        env.update({"HUB_HOME": str(self.root / "projects" / "alpha"), "HUB_PROJECT": "",
                    "HUB_SESSION": "t-race", "HUB_TMUX_SOCKET": "t-race"})
        h = util.load_hub(env)
        outcomes = {"cancel": 0, "sent": 0}
        for i in range(25):
            eid = f"race{i:02d}"
            self.write_inbox("alpha", "boss", [self.entry(eid, f"race-{i}")])
            barrier = threading.Barrier(2)
            res = {"cancel": None, "msg": "", "sent": False, "status": ""}
            def do_cancel():
                barrier.wait(5)
                ok, msg = self.ui.inbox_cancel("boss", eid)
                res["cancel"] = ok
                res["msg"] = msg
            def do_deliver():
                barrier.wait(5)
                with h.inbox_locked():
                    es = h.inbox_read("boss")
                    e = next(x for x in es if x["id"] == eid)
                    if e.get("status") == "queued" and not e.get("sent_ts"):
                        e["status"] = "sending"
                        h.inbox_write("boss", es)
                        e["status"] = "delivered"
                        e["delivered_ts"] = "now"
                        h.inbox_write("boss", es)
                        res["sent"] = True
            t1 = threading.Thread(target=do_cancel)
            t2 = threading.Thread(target=do_deliver)
            t1.start(); t2.start(); t1.join(10); t2.join(10)
            self.assertIsNotNone(res["cancel"], res)
            final = next(x for x in self.read_inbox("alpha", "boss") if x["id"] == eid)
            if res["cancel"]:
                outcomes["cancel"] += 1
                self.assertFalse(res["sent"], res)
                self.assertEqual(final["status"], "cancelled")
            else:
                outcomes["sent"] += 1
                self.assertTrue(res["sent"], res)
                self.assertEqual(final["status"], "delivered")
                self.assertIn("取消不了", res["msg"])
        self.assertEqual(outcomes["cancel"] + outcomes["sent"], 25)


if __name__ == "__main__":
    unittest.main()
