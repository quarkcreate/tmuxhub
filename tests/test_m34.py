import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class SendStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)
        run(self.h, "add", "a", "claude", "--model", "x")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_send_to_stopped_is_queued_with_hint(self):
        out = run(self.h, "send", "a", "hello")
        self.assertIn("还没启动", out)
        self.assertIn("排队", out)
        es = self.h.inbox_read("a")
        self.assertEqual(es[0]["status"], "queued")

    def test_ui_state_reports_queued_count(self):
        self.h.inbox_append("a", "tester", "hello")
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp),
                                                     "AGENTHUB_ROOT": str(self.tmp)})
        a = next(x for x in ui.state()["agents"] if x["name"] == "a")
        self.assertEqual(a["queued"], 1)
        self.assertEqual(a["st"], "off")


class DeliverdScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.h = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_project_pidfile_scoped(self):
        self.h._pane_cmdline = lambda pid: f"{self.h.HUB_BIN} deliverd --once"
        self.h.windows = lambda: set()
        pidfile = self.tmp / "state" / "deliverd.pid"
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        pidfile.write_text(str(os.getpid()))
        self.assertTrue(self.h.deliverd_running())
        pidfile.unlink()
        self.assertFalse(self.h.deliverd_running())

    def test_global_pidfile_requires_same_socket(self):
        root, env = util.isolated_root()
        try:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = str(v)
            h = util.load_module(util.ROOT / "hub", env)
            h._pane_cmdline = lambda pid: f"{h.HUB_BIN} deliverd --all"
            h.windows = lambda: set()
            (root / ".deliverd.pid").write_text(json.dumps({"pid": os.getpid(), "socket": "sockB"}))
            os.environ["HUB_TMUX_SOCKET"] = "sockA"
            self.assertFalse(h.deliverd_running())
            (root / ".deliverd.pid").write_text(json.dumps({"pid": os.getpid(), "socket": "sockA"}))
            self.assertTrue(h.deliverd_running())
        finally:
            util.safe_rmtree(root)

    def test_ensure_deliverd_wording(self):
        self.h.ensure_session = lambda: None
        self.h.deliverd_running = lambda: True
        out = run(self.h, "ensure-deliverd")
        self.assertIn("本项目", out)
        self.assertIn("已在运行", out)


class WorkdirTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_project_new_with_workdir_sets_member_cwd(self):
        wd = Path(tempfile.mkdtemp(prefix="work dir ", dir=str(util.TMPBASE)))
        try:
            run(self.h, "project", "new", "p1", "--workdir", str(wd))
            meta = self.h.projects.load()["projects"]["p1"]
            self.assertEqual(meta["workdir"], str(wd.resolve()))
            with self.h.use_project("p1"):
                a = self.h.reg()["agents"]["boss"]
            self.assertEqual(Path(a["cwd"]).resolve(), wd.resolve())
        finally:
            util.safe_rmtree(wd)

    def test_workdir_missing_needs_mkdir(self):
        base = Path(tempfile.mkdtemp(prefix="mkbase ", dir=str(util.TMPBASE)))
        wd = base / "new work dir"
        try:
            with self.assertRaises(SystemExit):
                run(self.h, "project", "new", "p2", "--workdir", str(wd))
            self.assertFalse(wd.exists())
            run(self.h, "project", "new", "p2", "--workdir", str(wd), "--mkdir")
            self.assertTrue(wd.is_dir())
            with self.h.use_project("p2"):
                self.assertEqual(Path(self.h.reg()["agents"]["boss"]["cwd"]).resolve(), wd.resolve())
        finally:
            util.safe_rmtree(base)

    def test_workdir_forbidden_locations(self):
        for bad in ("/", str(Path.home()), str(self.root / "projects" / "hq")):
            with self.assertRaises(SystemExit, msg=bad):
                run(self.h, "project", "new", "bad", "--workdir", bad)

    def test_browse_dirs_scope(self):
        home = Path(tempfile.mkdtemp(prefix="browsehome ", dir=str(util.TMPBASE)))
        self.addCleanup(util.safe_rmtree, home)
        old_home = os.environ.get("HOME")
        def restore_home():
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
        self.addCleanup(restore_home)
        os.environ["HOME"] = str(home)
        d = home / "browse sp"
        d.mkdir()
        (d / "sub a").mkdir()
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.root),
                                                     "AGENTHUB_ROOT": str(self.root)})
        r = ui.browse_dirs(str(d))
        self.assertEqual(r["path"], str(d.resolve()))
        self.assertIn("sub a", r["dirs"])
        self.assertIn("error", ui.browse_dirs("/etc"))

    @unittest.skipUnless(util.IS_DARWIN, "在 Finder 打开工作目录仅 macOS")
    def test_ui_project_new_flags_and_finder(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.root),
                                                     "AGENTHUB_ROOT": str(self.root)})
        calls = []
        ui.sh = lambda *a, **k: (calls.append(a), "ok")[1]
        ui.action({"act": "project_new", "name": "p9", "workdir": "/x y", "mkdir": True})
        joined = " ".join(" ".join(map(str, c)) for c in calls)
        self.assertIn("--workdir", joined)
        self.assertIn("/x y", joined)
        self.assertIn("--mkdir", joined)
        # Finder 打开登记的 workdir
        d = Path(tempfile.mkdtemp(prefix="finder ", dir=str(util.TMPBASE)))
        try:
            reg = {"projects": {"pd": {"name": "pd", "workdir": str(d)}}}
            (self.root / "projects.json").write_text(json.dumps(reg))
            opened = []
            orig_run = ui.subprocess.run
            ui.subprocess.run = lambda a, **k: (opened.append(a), subprocess.CompletedProcess(a, 0))[1]
            try:
                msg = ui.action({"act": "open_workdir", "name": "pd"})
            finally:
                ui.subprocess.run = orig_run
            self.assertIn("Finder", msg)
            self.assertEqual(opened[0][:2], ["open", "--"])
            self.assertEqual(Path(opened[0][2]).resolve(), d.resolve())
        finally:
            util.safe_rmtree(d)


class TrustAskTest(unittest.TestCase):
    def test_trust_prompt_is_ask(self):
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = v
            h = util.load_hub(env)
            text = ("Do you trust the files in this folder?\n"
                    "❯ 1. Yes, proceed\n  2. No, exit\n")
            self.assertEqual(h.hubstate.screen_status(text, "claude", lambda k, t: False), "ask")
        finally:
            util.safe_rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
