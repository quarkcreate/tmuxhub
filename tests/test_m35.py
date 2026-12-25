import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class ResolutionTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        for k in ("HUB_HOME", "HUB_PROJECT", "AGENTHUB_ROOT", "HUB_SESSION", "HUB_TMUX_SOCKET"):
            os.environ.pop(k, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)

    def test_default_is_hq(self):
        root = Path(tempfile.mkdtemp(prefix="agenthub-root-"))
        try:
            h = util.load_module(util.ROOT / "hub", {"AGENTHUB_ROOT": str(root)})
            self.assertTrue(h.MULTI)
            self.assertEqual(h.PROJECT, "hq")
            self.assertEqual(h.HOME, root / "projects" / "hq")
            self.assertEqual(h.SESSION, "hub-hq")
        finally:
            util.safe_rmtree(root)

    def test_env_project_beats_nothing(self):
        root = Path(tempfile.mkdtemp(prefix="agenthub-root-"))
        try:
            h = util.load_module(util.ROOT / "hub", {"AGENTHUB_ROOT": str(root), "HUB_PROJECT": "p2"})
            self.assertEqual((h.PROJECT, h.HOME), ("p2", root / "projects" / "p2"))
            self.assertEqual(h.SESSION, "hub-p2")
        finally:
            util.safe_rmtree(root)

    def test_hub_home_is_legacy(self):
        legacy = Path(tempfile.mkdtemp(prefix="agenthub-legacy-"))
        try:
            h = util.load_module(util.ROOT / "hub", {"HUB_HOME": str(legacy), "HUB_SESSION": "old"})
            self.assertFalse(h.MULTI)
            self.assertIsNone(h.PROJECT)
            self.assertEqual(h.HOME, legacy)
            self.assertEqual(h.SESSION, "old")
        finally:
            util.safe_rmtree(legacy)

    def test_import_ignores_host_argv_project(self):
        # 被 import 时不解析宿主的 -p（否则 unittest 的 -p 会把项目名吃掉、破坏隔离）
        legacy = Path(tempfile.mkdtemp(prefix="agenthub-legacy-"))
        saved_argv = sys.argv
        sys.argv = ["python3", "-m", "unittest", "-p", "test_x.py"]
        try:
            h = util.load_module(util.ROOT / "hub", {"HUB_HOME": str(legacy), "HUB_SESSION": "x"})
            self.assertFalse(h.MULTI)
            self.assertIsNone(h.ARGV_PROJECT)
            self.assertEqual(h.HOME, legacy)
        finally:
            sys.argv = saved_argv
            util.safe_rmtree(legacy)

    def test_project_arg_beats_env(self):
        root = Path(tempfile.mkdtemp(prefix="agenthub-root-"))
        saved_argv = sys.argv
        sys.argv = ["hub", "-p", "argvproj", "status"]
        try:
            h = util.load_module(util.ROOT / "hub", {"AGENTHUB_ROOT": str(root), "HUB_PROJECT": "envproj"})
            self.assertEqual(h.ARGV_PROJECT, "argvproj")
            self.assertEqual(h.PROJECT, "argvproj")
            self.assertEqual(h.ARGV, ["status"])
        finally:
            sys.argv = saved_argv
            util.safe_rmtree(root)


class ProjectTest(unittest.TestCase):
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

    def test_hq_auto_created(self):
        reg = self.h.projects.load()
        self.assertIn("hq", reg["projects"])
        with self.h.use_project("hq"):
            r = self.h.reg()
            self.assertEqual(r["boss"], "boss")
            self.assertIn("boss", r["agents"])
            self.assertEqual(r["agents"]["boss"]["role"], "大总管")

    def test_new_ls_archive_show(self):
        run(self.h, "project", "new", "p1", "--title", "项目一", "--goal", "做点事")
        reg = self.h.projects.load()
        self.assertEqual(reg["projects"]["p1"]["title"], "项目一")
        self.assertTrue((self.root / "projects" / "p1" / "agents.json").exists())
        out = run(self.h, "project", "ls")
        self.assertIn("p1", out)
        run(self.h, "project", "archive", "p1")
        self.assertEqual(self.h.projects.load()["projects"]["p1"]["status"], "archived")
        self.assertIn("p1", run(self.h, "project", "show", "p1"))

    def test_cross_project_send_lands_in_target_inbox(self):
        run(self.h, "project", "new", "p1")
        self.h._caller_window = lambda: ("hq", "boss")  # 当前在 hq 的 boss 窗口里，发件人应为 hq/boss
        run(self.h, "send", "p1/boss", "你好，项目一")
        inbox = self.root / "projects" / "p1" / "inbox" / "boss.jsonl"
        self.assertTrue(inbox.exists())
        e = json.loads(inbox.read_text().splitlines()[0])
        self.assertEqual(e["from"], "hq/boss")
        self.assertEqual(e["to"], "boss")
        self.assertEqual(e["status"], "queued")

    def test_new_with_team_and_boss_provider(self):
        run(self.h, "project", "new", "p2", "--team", "research", "--boss-provider", "glm")
        with self.h.use_project("p2"):
            r = self.h.reg()
        self.assertEqual(r["boss"], "boss")
        self.assertEqual(r["agents"]["boss"]["provider"], "glm")
        self.assertIn("researcher", r["agents"])

    def test_reverse_cross_send_sender(self):
        # 全新安装默认暂停大总管；这里模拟升级后已开启的状态，验证发件人归属
        with self.h.use_project("hq"):
            with self.h.locked():
                r = self.h.reg()
                r["agents"]["boss"].pop("stopped", None)
                r["agents"]["boss"].pop("default_paused", None)
                self.h.save(self.h.AGENTS, r)
        run(self.h, "project", "new", "p1")
        with self.h.use_project("p1"):
            self.h._caller_window = lambda: ("p1", "boss")  # 模拟真在 p1 的 boss 窗口里
            run(self.h, "send", "hq/boss", "汇报")
        inbox = self.root / "projects" / "hq" / "inbox" / "boss.jsonl"
        e = json.loads(inbox.read_text().splitlines()[0])
        self.assertEqual(e["from"], "p1/boss")

    def test_status_all_aggregates(self):
        run(self.h, "project", "new", "p1")
        with self.h.use_project("p1"):
            run(self.h, "task", "add", "任务甲")
            run(self.h, "task", "add", "任务乙", "--to", "boss")
        rows = json.loads(run(self.h, "status", "--all", "--json"))
        by = {r["name"]: r for r in rows}
        self.assertIn("hq", by)
        self.assertEqual(by["p1"]["tasks"]["待办"], 1)
        self.assertEqual(by["p1"]["tasks"]["已分配"], 1)
        self.assertEqual(by["p1"]["boss"], "boss")

    def test_migrate_legacy_keeps_session_id(self):
        legacy = Path(tempfile.mkdtemp(prefix="agenthub-old-"))
        try:
            sid = "11111111-2222-3333-4444-555555555555"
            (legacy / "agents.json").write_text(json.dumps(
                {"boss": "a", "agents": {"a": {"kind": "claude", "session_id": sid}}}))
            (legacy / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
            run(self.h, "migrate-legacy", str(legacy), "oldproj")
            copied = json.loads((self.root / "projects" / "oldproj" / "agents.json").read_text())
            self.assertEqual(copied["agents"]["a"]["session_id"], sid)
            self.assertTrue((legacy / "agents.json").exists())  # 旧目录不删
        finally:
            util.safe_rmtree(legacy)

    def test_deliverd_iterates_all_projects(self):
        run(self.h, "project", "new", "p1")
        seen = []
        real = self.h.deliver_pass
        self.h.deliver_pass = lambda *a, **k: (seen.append(self.h.PROJECT), [])[1]
        try:
            self.h._deliver_round()
        finally:
            self.h.deliver_pass = real
        self.assertEqual(set(seen), {"hq", "p1"})
        self.assertEqual(set(self.h.active_project_names()), {"hq", "p1"})

    def test_config_defaults_and_set(self):
        cfg = self.h.hubconfig.load()
        for k in ("tmp_dir", "backup_dir", "backup_interval_min"):
            self.assertIn(k, cfg)
        self.assertTrue((self.root / "config.json").exists())
        run(self.h, "config", "set", "backup_interval_min", "7")
        self.assertEqual(self.h.hubconfig.load()["backup_interval_min"], 7)
        self.assertIn("7", run(self.h, "config", "get", "backup_interval_min"))

    def test_tmp_dir_injected_into_project_env(self):
        os.environ["HUB_TMUX_SOCKET"] = "sockX"
        td = self.h.hubconfig.tmp_dir()
        env = self.h._project_env_prefix()
        self.assertIn("TMPDIR=", env)
        self.assertIn(td, env)
        self.assertIn("HUB_TMP=", env)

    def test_deliverd_cmd_carries_session_and_socket(self):
        os.environ["HUB_TMUX_SOCKET"] = "sockY"
        cmd = self.h._deliverd_cmd()
        self.assertIn("HUB_SESSION=", cmd)
        self.assertIn("hub-hq", cmd)
        self.assertIn("sockY", cmd)
        self.assertIn("deliverd --all", cmd)

    def test_launch_path_prepends_code_dir(self):
        cmd = self.h.launch_shell("x", {"kind": "claude", "provider": "claude", "model": "x",
                                        "cwd": str(self.root), "session_id": "sid"})
        self.assertIn("export PATH=", cmd)
        self.assertIn(str(self.h.CODEDIR), cmd)
        # 机制验证：PATH 前置后 command -v hub 指向产品
        import subprocess as sp
        out = sp.run(["bash", "-c", f'export PATH={self.h.q(str(self.h.CODEDIR))}:"$PATH"; command -v hub'],
                     capture_output=True, text=True)
        self.assertEqual(Path(out.stdout.strip()).resolve(), (self.h.CODEDIR / "hub").resolve())

    def test_doctor_flags_product_hub(self):
        os.environ["PATH"] = f"{self.h.CODEDIR}:{os.environ.get('PATH', '')}"
        problems = self.h.doctor_findings()
        self.assertFalse(any("PATH 上的 hub" in p for p in problems), problems)

    def test_backup_pushes_and_skips_without_new_commits(self):
        bdir = self.root / "backup"
        bdir.mkdir()
        cfg = self.h.hubconfig.load()
        cfg.update(backup_dir=str(bdir), backup_interval_min=1)
        self.h.hubconfig.save(cfg)
        (self.h.projects.project_dir("hq") / "note.txt").write_text("hi")
        self.h._backup_if_due()
        bare = bdir / "hq.git"
        self.assertTrue(bare.exists())
        head1 = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
        self.assertTrue(head1)
        (self.h.projects.project_dir("hq") / ".last_backup").write_text("0")
        self.h._backup_if_due()  # 没有新提交：不应产生新 HEAD
        head2 = subprocess.run(["git", "--git-dir", str(bare), "rev-parse", "HEAD"],
                               capture_output=True, text=True).stdout.strip()
        self.assertEqual(head1, head2)

    def test_backup_skips_when_disk_missing(self):
        cfg = self.h.hubconfig.load()
        cfg.update(backup_dir=str(self.root / "no-such-disk"), backup_interval_min=1)
        self.h.hubconfig.save(cfg)
        self.h._backup_if_due()  # 不应抛错
        self.assertFalse((self.root / "no-such-disk" / "hq.git").exists())

    def test_hub_md_has_three_roles(self):
        text = (self.h.CODEDIR / "HUB.md").read_text()
        for s in ("大总管", "项目总管", "执行者"):
            self.assertIn(s, text)

    def test_send_triggers_ensure_deliverd(self):
        run(self.h, "project", "new", "p1")
        os.environ["HUB_DELIVERD_AUTO"] = "1"
        os.environ["HUB_ALLOW_AUTOUP"] = "1"  # 隔离根默认不自动起；本用例专门测自动拉起
        calls = []
        real = self.h.ensure_deliverd
        self.h.ensure_deliverd = lambda: (calls.append(1), False)[1]
        try:
            with self.h.use_project("p1"):
                self.h.deliver("boss", "hi")
        finally:
            self.h.ensure_deliverd = real
            os.environ["HUB_DELIVERD_AUTO"] = "0"
            os.environ.pop("HUB_ALLOW_AUTOUP", None)
        self.assertTrue(calls)


class UITest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        run(self.h, "project", "new", "p1", "--title", "一")

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_pick_project_and_context(self):
        self.assertTrue(self.ui.MULTI)
        self.assertEqual(self.ui.pick_project(None), "hq")
        self.assertEqual(self.ui.pick_project({"project": ["p1"]}), "p1")
        with self.ui.use_project("p1"):
            self.assertEqual(self.ui.PROJECT, "p1")
            self.assertEqual(self.ui.HOME, self.root / "projects" / "p1")
            self.assertEqual(self.ui.SESSION, "hub-p1")
        self.assertEqual(self.ui.PROJECT, "hq")

    def test_ui_state_has_multi_and_backup_fields(self):
        with self.ui.use_project("p1"):
            s = self.ui.state()
        self.assertTrue(s["multi"])
        self.assertEqual(s["project"], "p1")
        self.assertIn("backup_ok", s)

    def test_action_project_new_and_config_set(self):
        msg = self.ui.action({"act": "project_new", "name": "p2", "title": "二"})
        self.assertIn("p2", self.h.projects.load()["projects"])
        self.ui.action({"act": "config_set", "key": "backup_interval_min", "value": "9"})
        self.assertEqual(self.h.hubconfig.load()["backup_interval_min"], 9)

    def test_read_file_is_project_scoped(self):
        d = self.root / "projects" / "p1"
        (d / "out.md").write_text("hello")
        with self.ui.use_project("p1"):
            self.assertEqual(self.ui.read_file(str(d / "out.md"), agent="boss")["text"], "hello")
        with self.ui.use_project("hq"):
            self.assertIn("error", self.ui.read_file("/etc/hosts", agent="boss"))


if __name__ == "__main__":
    unittest.main()
