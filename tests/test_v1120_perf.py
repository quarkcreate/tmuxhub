"""1.1.20 性能前置：方案 1 直读 Key 请求 + 读改写文件共用锁（跨进程不丢修改）。"""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import util


class KeyRequestPollTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.root = Path(tempfile.mkdtemp(prefix="v1120-key-", dir=str(util.TMPBASE)))
        self.home = self.root / "single-home"
        self.home.mkdir()
        env = {
            "HUB_HOME": str(self.home), "AGENTHUB_ROOT": str(self.root),
            "HUB_PROJECT": "", "HUB_SESSION": "", "HUB_TMUX_SOCKET": "",
            "HUB_AGENT": "tester", "HUB_HELPER": "", "HUB_WATCHDOG": "0",
            "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0",
            "HUB_BACKUP_DIR": str(self.root / "backup"),
            "HUB_TMP_DIR": str(self.root / "tmp"),
            "HOME": str(self.home),
        }
        os.environ.update(env)
        os.environ.pop("HUB_KEYWAIT", None)
        projects = {}
        for name, status in (("hq", "active"), ("p1", "active"), ("p2", "active"), ("arch", "archived")):
            d = self.root / "projects" / name
            (d / "state").mkdir(parents=True)
            projects[name] = {"name": name, "title": name, "status": status, "dir": str(d)}
        (self.root / "projects.json").write_text(json.dumps({"projects": projects}, ensure_ascii=False))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.ui.MULTI = True
        self.ui.PROJECT = "hq"
        self.ui.HOME = self.root / "projects" / "hq"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def _clear(self):
        for d in (self.root / "projects").iterdir():
            p = d / "state" / "key_request.json"
            if p.is_dir():
                import shutil
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()

    def _write(self, project, payload=None, raw=None):
        p = self.root / "projects" / project / "state" / "key_request.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(raw if raw is not None else json.dumps(payload, ensure_ascii=False))

    def _old_poll(self):
        """旧 /api/key_request 逻辑：逐项目启动 hub provider key-pending 子进程。"""
        names = list(self.ui.projects.active().keys()) if self.ui.MULTI else [None]
        found = {}
        for nm in names:
            c2 = self.ui.use_project(nm) if nm else nullcontext()
            with c2:
                out = self.ui.sh(self.ui.HUB, "provider", "key-pending", timeout=10).strip()
            try:
                d2 = json.loads(out)
            except ValueError:
                d2 = {}
            if d2.get("nonce"):
                found = d2
                break
        return found

    def _new_poll(self):
        with mock.patch.object(self.ui, "sh", side_effect=AssertionError("方案1不应调用 sh")), \
             mock.patch.object(self.ui.subprocess, "run", side_effect=AssertionError("方案1不应启动子进程")), \
             mock.patch.object(self.ui.subprocess, "Popen", side_effect=AssertionError("方案1不应启动子进程")):
            return self.ui.key_request_poll_ui()

    def _compare(self):
        old = self._old_poll()
        new = self._new_poll()
        self.assertEqual(new, old)
        return new

    def test_plan1_new_matches_old_case_by_case_without_subprocess(self):
        now = time.time()
        req = {"id": "claude", "nonce": "abc123", "ts": now - 10, "extra": "keep"}
        # 无文件
        self.assertEqual(self._compare(), {})
        # 合法请求（保留完整请求体和额外字段）
        self._write("hq", req)
        self.assertEqual(self._compare(), req)
        # 多个 active 项目：按 projects.active 顺序取第一个
        p1req = {"id": "deepseek", "nonce": "p1nonce", "ts": now - 5}
        self._write("p1", p1req)
        self.assertEqual(self._compare(), req)
        # 第一个过期后取第二个
        self._write("hq", {"id": "claude", "nonce": "old", "ts": now - 200})
        self.assertEqual(self._compare(), p1req)
        # 归档项目跳过（即使有合法请求）
        self._clear()
        self._write("arch", req)
        self.assertEqual(self._compare(), {})
        self._write("p2", p1req)
        self.assertEqual(self._compare(), p1req)
        # 坏 JSON / 根非对象 / ts 非数字 / null / 缺 ts / 缺 nonce / 空 nonce
        self._clear()
        for desc, raw in (
            ("bad-json", "{bad"),
            ("root-list", "[1, 2]"),
            ("root-str", '"x"'),
            ("ts-nonnumeric", json.dumps({"nonce": "n", "ts": "oops"})),
            ("ts-null", json.dumps({"nonce": "n", "ts": None})),
            ("missing-ts", json.dumps({"nonce": "n"})),
            ("missing-nonce", json.dumps({"ts": now})),
            ("empty-nonce", json.dumps({"nonce": "", "ts": now})),
        ):
            self._clear()
            self._write("hq", raw=raw)
            with self.subTest(case=desc):
                self.assertEqual(self._compare(), {})
        # 文件路径是目录 → OSError
        self._clear()
        (self.root / "projects" / "hq" / "state" / "key_request.json").mkdir()
        self.assertEqual(self._compare(), {})
        # HUB_KEYWAIT：自定义有效期 / 过期 / 非数字显式当无请求
        self._clear()
        self._write("hq", {"id": "claude", "nonce": "n", "ts": now - 500})
        os.environ["HUB_KEYWAIT"] = "1000"
        self.assertEqual(self._compare(), {"id": "claude", "nonce": "n", "ts": now - 500})
        self._write("hq", {"id": "claude", "nonce": "n", "ts": now - 5})
        os.environ["HUB_KEYWAIT"] = "1"
        self.assertEqual(self._compare(), {})
        self._write("hq", {"id": "claude", "nonce": "n", "ts": now - 1})
        os.environ["HUB_KEYWAIT"] = "abc"
        self.assertEqual(self._compare(), {})
        os.environ.pop("HUB_KEYWAIT", None)
        # 恰好等于边界：hub 用 > max_age，等于仍有效；超过才过期
        self._clear()
        self._write("p1", {"id": "deepseek", "nonce": "edge", "ts": 100.0})
        self.assertEqual(self.ui.key_request_pending_ui("p1", max_age=10, now=110.0),
                         {"id": "deepseek", "nonce": "edge", "ts": 100.0})
        self.assertIsNone(self.ui.key_request_pending_ui("p1", max_age=10, now=110.001))

    def test_key_request_http_endpoint_direct_reads_without_subprocess(self):
        req = {"id": "claude", "nonce": "http123", "ts": time.time() - 1}
        self._write("hq", req)
        self.ui.TOKEN = "key-token"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with mock.patch.object(self.ui, "sh", side_effect=AssertionError("不应调用 sh")), \
                 mock.patch.object(self.ui.subprocess, "run", side_effect=AssertionError("不应启动子进程")):
                r = urllib.request.Request(
                    f"http://127.0.0.1:{srv.server_address[1]}/api/key_request?project=hq",
                    headers={"X-UI-Token": "key-token"})
                with urllib.request.urlopen(r, timeout=5) as resp:
                    got = json.loads(resp.read().decode())
        finally:
            srv.shutdown(); srv.server_close(); th.join(timeout=2)
        self.assertEqual(got, req)


_WORKER = r"""
import contextlib, importlib.machinery, importlib.util, io, os, sys, time
from pathlib import Path

def load(path):
    loader = importlib.machinery.SourceFileLoader("wmod", path)
    spec = importlib.util.spec_from_loader("wmod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod

role = os.environ["W_ROLE"]
mod = load(os.environ["W_MODULE"])
Path(os.environ["W_READY"]).write_text("1")
while not os.path.exists(os.environ["W_START"]):
    time.sleep(0.001)
n = int(os.environ.get("W_ITER", "20"))
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    for _ in range(n):
        if role == "ui":
            mod.action({"act": "chief_hint_dismiss"})
        elif role == "hub":
            mod.cmd_config(["set", os.environ["W_KEY"], os.environ["W_VAL"]])
        elif role == "keycreate":
            r = mod.key_request_create("deepseek")
            if not (isinstance(r, dict) and r.get("nonce")):
                raise SystemExit("bad key request")
        else:
            raise SystemExit("bad role")
"""


class FileLockConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="v1120-lock-", dir=str(util.TMPBASE)))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_"))}
        self.env["HUB_LANG"] = "zh"
        self.env.update({
            "TMPDIR": str(util.TMPBASE), "PYTHONDONTWRITEBYTECODE": "1",
            "AGENTHUB_ROOT": str(self.root), "HUB_HOME": str(self.root),
            "HUB_PROJECT": "", "HUB_HELPER": "", "HUB_WATCHDOG": "0",
            "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0",
        })

    def tearDown(self):
        util.safe_rmtree(self.root)

    def _spawn(self, role, module, name, extra=None):
        ready = self.root / f"ready-{name}"
        start = self.root / "start"
        env = dict(self.env, W_ROLE=role, W_MODULE=str(module), W_READY=str(ready),
                   W_START=str(start), W_ITER="20")
        if extra:
            env.update({k: str(v) for k, v in extra.items()})
        return subprocess.Popen([sys.executable, "-c", _WORKER], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True), ready, start

    def _wait_file(self, p, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            if Path(p).exists():
                return True
            time.sleep(0.01)
        return False

    def test_two_processes_config_rmw_keep_both_cli_and_panel(self):
        for rnd in range(2):
            cfg = self.root / "config.json"
            if cfg.exists():
                cfg.unlink()
            start = self.root / "start"
            if start.exists():
                start.unlink()
            ui_proc, ui_ready, start = self._spawn("ui", util.ROOT / "ui.py", f"ui-{rnd}")
            hub_proc, hub_ready, _ = self._spawn("hub", util.ROOT / "hub", f"hub-{rnd}",
                                                 {"W_KEY": "backup_interval_min", "W_VAL": "9"})
            self.assertTrue(self._wait_file(ui_ready), "ui worker 未就绪")
            self.assertTrue(self._wait_file(hub_ready), "hub worker 未就绪")
            start.write_text("1")
            outs = []
            for p in (ui_proc, hub_proc):
                out, err = p.communicate(timeout=20)
                outs.append((p.returncode, out, err))
            self.assertEqual([x[0] for x in outs], [0, 0], outs)
            data = json.loads(cfg.read_text())
            self.assertIs(data.get("chief_hint_dismissed"), True, data)
            self.assertEqual(data.get("backup_interval_min"), 9, data)

    def test_two_processes_key_request_create_no_corruption(self):
        start = self.root / "start"
        if start.exists():
            start.unlink()
        a, ra, _ = self._spawn("keycreate", util.ROOT / "hub", "ka", {"W_ITER": "12"})
        b, rb, _ = self._spawn("keycreate", util.ROOT / "hub", "kb", {"W_ITER": "12"})
        self.assertTrue(self._wait_file(ra), "key worker a 未就绪")
        self.assertTrue(self._wait_file(rb), "key worker b 未就绪")
        start.write_text("1")
        for p in (a, b):
            out, err = p.communicate(timeout=20)
            self.assertEqual(p.returncode, 0, out + err)
        p = self.root / "state" / "key_request.json"
        req = json.loads(p.read_text())
        self.assertTrue(req.get("nonce"))
        self.assertEqual(req.get("id"), "deepseek")
        self.assertFalse((self.root / "state" / "key_request.tmp").exists())

    def test_key_request_submit_lock_does_not_wrap_keychain_subprocess(self):
        env = dict(self.env)
        h = util.load_hub(env)
        req = h.key_request_create("deepseek")
        state = {"depth": 0, "max": 0, "at_keychain": None}

        @contextlib.contextmanager
        def wrapped():
            state["depth"] += 1
            state["max"] = max(state["max"], state["depth"])
            try:
                yield
            finally:
                state["depth"] -= 1

        def fake_keychain(pid, key):
            state["at_keychain"] = state["depth"]
            return True, ""

        old_lock, old_keychain = h.key_request_locked, h.keychain_set
        h.key_request_locked, h.keychain_set = wrapped, fake_keychain
        try:
            ok, msg = h.key_request_submit(req["nonce"], "sk-secret")
        finally:
            h.key_request_locked, h.keychain_set = old_lock, old_keychain
        self.assertTrue(ok, msg)
        self.assertEqual(state["at_keychain"], 0, "keychain 子进程必须在文件锁外运行")
        self.assertGreaterEqual(state["max"], 1)
        self.assertFalse((self.root / "state" / "key_request.json").exists())
        self.assertTrue((self.root / "state" / "key_result.json").exists())


class ReadOnlyGlobalOpsTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        self.work = Path(tempfile.mkdtemp(prefix="v1120-work-", dir=str(util.TMPBASE)))
        self.project = self.root / "projects" / "demo"
        (self.project / "state").mkdir(parents=True)
        (self.project / "inbox").mkdir(parents=True)
        (self.root / "tmp").mkdir()
        (self.root / "backup").mkdir()
        reg = {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.work)},
            "cx": {"kind": "codex", "cwd": str(self.work)}}}
        (self.project / "agents.json").write_text(json.dumps(reg))
        (self.project / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
        (self.root / "projects.json").write_text(json.dumps({"projects": {
            "demo": {"name": "demo", "title": "demo", "dir": str(self.project),
                     "session": "hub-demo", "workdir": str(self.work), "status": "active"}}}))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_"))}
        self.env["HUB_LANG"] = "zh"
        self.env.update({k: str(v) for k, v in env.items() if v is not None})
        self.env.update({
            "AGENTHUB_ROOT": str(self.root), "HUB_PROJECT": "demo", "HUB_AGENT": "cx",
            "HUB_HOME": str(self.project), "HUB_NOTIFY": "0", "HUB_DELIVERD_AUTO": "0",
            "HUB_BACKUP_DIR": str(self.root / "backup"), "HUB_TMP_DIR": str(self.root / "tmp"),
            "TMPDIR": str(self.root / "tmp"), "HOME": str(self.work),
            "PYTHONDONTWRITEBYTECODE": "1",
        })

    def tearDown(self):
        for p in (self.root, self.root / "projects"):
            try:
                p.chmod(0o755)
            except OSError:
                pass
        util.safe_rmtree(self.root)
        util.safe_rmtree(self.work)

    def _readonly(self):
        (self.root / "projects").chmod(0o555)
        self.root.chmod(0o555)

    def _hub(self, *args):
        r = subprocess.run([sys.executable, str(util.ROOT / "hub"), *args], env=self.env,
                           cwd=self.work, capture_output=True, text=True, timeout=30)
        out = r.stdout + r.stderr
        self.assertNotIn("Traceback", out, f"hub {args} 不应打印堆栈：\n{out}")
        return r, out

    def _ops(self):
        r, out = self._hub("task", "add", "审查", "--to", "cx")
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("任务 #1", out)
        r, out = self._hub("task", "note", "1", "已看")
        self.assertEqual(r.returncode, 0, out)
        r, out = self._hub("task", "done", "1", "审查完成")
        self.assertEqual(r.returncode, 0, out)
        r, out = self._hub("send", "boss", "审查完成，请验收")
        self.assertEqual(r.returncode, 0, out)
        r, out = self._hub("ls")
        self.assertEqual(r.returncode, 0, out)
        r, out = self._hub("task", "ls")
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("Traceback", out)
        tasks = json.loads((self.project / "tasks.json").read_text())
        self.assertEqual(tasks["items"][0]["status"], "完成")
        self.assertTrue(tasks["items"][0]["notes"])

    def test_ops_work_with_complete_config_and_readonly_global_dir(self):
        hc = util.load_module(util.ROOT / "hubconfig.py", self.env)
        hc.save(hc.defaults())
        lock = self.root / ".config.lock"
        if lock.exists():
            lock.unlink()
        before = (self.root / "config.json").read_bytes()
        self._readonly()
        self._ops()
        self.assertEqual((self.root / "config.json").read_bytes(), before)
        self.assertFalse(lock.exists())

    def test_ops_work_when_config_missing_and_global_dir_readonly(self):
        self.assertFalse((self.root / "config.json").exists())
        self._readonly()
        self._ops()
        self.assertFalse((self.root / ".config.lock").exists())

    def test_config_set_readonly_is_plain_error_not_success(self):
        hc = util.load_module(util.ROOT / "hubconfig.py", self.env)
        hc.save(hc.defaults())
        before = (self.root / "config.json").read_bytes()
        self._readonly()
        r, out = self._hub("config", "set", "backup_interval_min", "9")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("保存设置失败", out)
        self.assertIn("设置没有保存", out)
        self.assertNotIn("= 9", out)
        self.assertEqual((self.root / "config.json").read_bytes(), before)

    def test_ensure_complete_config_skips_lock_and_write(self):
        env = dict(self.env)
        env["HUB_HOME"] = str(self.root / "single")
        hc = util.load_module(util.ROOT / "hubconfig.py", env)
        hc.save(hc.defaults())
        before = (self.root / "config.json").read_bytes()
        with mock.patch.object(hc, "locked", side_effect=AssertionError("齐全时不应拿锁")):
            got = hc.ensure()
        self.assertIn("notify", got)
        self.assertEqual((self.root / "config.json").read_bytes(), before)
        # 真要写时：进锁后重读，发现别人已写好齐全配置就不再覆盖
        (self.root / "config.json").unlink()
        entered = {"n": 0}

        @contextlib.contextmanager
        def fake_locked():
            entered["n"] += 1
            cfg = dict(hc.defaults(), notify=False, backup_interval_min=17)
            hc.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
            yield

        with mock.patch.object(hc, "locked", fake_locked):
            got = hc.ensure()
        self.assertEqual(entered["n"], 1)
        self.assertIs(got["notify"], False)
        self.assertEqual(got["backup_interval_min"], 17)

    def test_panel_chief_hint_dismiss_readonly_plain_error(self):
        env = dict(self.env, HUB_PROJECT="", HUB_HOME=str(self.project))
        ui = util.load_module(util.ROOT / "ui.py", env)
        self._readonly()
        msg = ui.action({"act": "chief_hint_dismiss"})
        self.assertIn("保存设置失败", msg)
        self.assertNotIn("已暂不提示", msg)

    def test_key_request_lock_is_in_project_dir_and_survives_readonly_global(self):
        env = dict(self.env)
        env.update({"HUB_PROJECT": "", "HUB_HOME": str(self.project), "HUB_AGENT": "cx"})
        h = util.load_hub(env)
        self._readonly()
        req = h.key_request_create("deepseek")
        self.assertTrue(req.get("nonce"))
        self.assertTrue((self.project / "state" / ".key_request.lock").exists())
        self.assertFalse((self.root / ".key_request.lock").exists())
        self.assertFalse((self.root / "state" / ".key_request.lock").exists())


class BrokenConfigTest(unittest.TestCase):
    """config.json 写坏了：绝不能用默认值盖掉（会丢设置、放宽权限）。"""

    def setUp(self):
        self.old = dict(os.environ)
        self.root, env = util.isolated_root()
        self.hc = util.load_module(util.ROOT / "hubconfig.py", {k: v for k, v in env.items() if v is not None})
        self.hc.CONFIG.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.root)

    def test_ensure_never_overwrites_broken_file(self):
        for bad in ('{"approve_on_behalf": false,, }', "", "[1, 2]"):
            self.hc.CONFIG.write_text(bad)
            cfg = self.hc.ensure()
            self.assertEqual(self.hc.CONFIG.read_text(), bad)
            self.assertIn("approve_rules", cfg)  # 照样能用，不崩

    def test_missing_file_and_missing_keys_are_still_filled(self):
        self.hc.CONFIG.unlink(missing_ok=True)
        self.hc.ensure()
        self.assertTrue(self.hc.CONFIG.exists())
        self.hc.CONFIG.write_text('{"approve_on_behalf": false}')
        self.hc.ensure()
        self.assertIs(json.loads(self.hc.CONFIG.read_text())["approve_on_behalf"], False)
        self.assertIn("notify", json.loads(self.hc.CONFIG.read_text()))

    def test_saving_over_broken_file_keeps_a_copy(self):
        bad = '{"approve_rules": {"deny_prefixes": ["rm"]},, }'
        self.hc.CONFIG.write_text(bad)
        self.hc.save(self.hc.load())
        kept = list(self.hc.CONFIG.parent.glob("config.json.bad-*"))
        self.assertEqual([k.read_text() for k in kept], [bad])
        self.hc.save(self.hc.load())
        self.assertEqual(len(list(self.hc.CONFIG.parent.glob("config.json.bad-*"))), 1)


if __name__ == "__main__":
    unittest.main()
