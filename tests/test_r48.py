import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class WorkdirSafetyTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        self.home = self.root / "fakehome"
        self.home.mkdir()
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.home)
        self.h = util.load_module(util.ROOT / "hub", env)

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_invalid_dirs_rejected_before_mkdir(self):
        bad = [self.root / "projects" / "evil_mk", self.root / "sub_inside", self.home / ".ssh",
               Path("/etc"), Path("/"), self.home]
        for p in bad:
            with self.assertRaises(SystemExit, msg=str(p)):
                self.h.resolve_project_workdir({"workdir": str(p), "mkdir": True})
            self.assertFalse((self.root / "projects" / "evil_mk").exists(), p)
            self.assertFalse((self.root / "sub_inside").exists(), p)

    def test_case_insensitive_forbidden_paths(self):
        paths = [self.home / ".SSH", self.home / "LIBRARY" / "KEYCHAINS"]
        if util.IS_DARWIN:  # Linux 区分大小写，全大写的就是另一个目录
            paths += [Path(str(self.root).upper()), Path(str(self.home).upper())]
        for p in paths:
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.name.lower() in (".ssh", "keychains"):
                p.mkdir(exist_ok=True)
            with self.assertRaises(SystemExit, msg=str(p)):
                self.h.resolve_project_workdir({"workdir": str(p), "mkdir": False})

    def test_valid_spaced_dir_created_after_validation(self):
        base = Path(tempfile.mkdtemp(prefix="wd-base-", dir=str(util.SAFE_BASE)))
        p = base / "My Projects" / "app one"
        try:
            got = self.h.resolve_project_workdir({"workdir": str(p), "mkdir": True})
            self.assertTrue(p.is_dir())
            self.assertEqual(got, p.resolve())
        finally:
            util.safe_rmtree(base)

    def test_project_new_failure_leaves_no_project(self):
        bad = self.root / "projects" / "badproj"
        with self.assertRaises(SystemExit):
            run(self.h, "project", "new", "badproj", "--workdir", str(bad), "--mkdir")
        self.assertNotIn("badproj", self.h.projects.load()["projects"])
        self.assertFalse(bad.exists())


class TemplateFallbackTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.root / "home")
        Path(os.environ["HOME"]).mkdir()
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()

    def tearDown(self):
        util.safe_rmtree(self.root)

    def test_new_hq_boss_records_start_time(self):
        with self.h.use_project("hq"):
            r = self.h.reg()
        self.assertEqual(r["boss"], "boss")
        self.assertGreater(r["boss_since"], 0)

    def test_members_json_provider_fallback_and_model_reset(self):
        members = [{"name": "coder", "provider": "ollama", "model": ""},
                   {"name": "reviewer", "provider": "claude", "model": ""}]
        run(self.h, "project", "new", "pd", "--team", "coding",
            "--members-json", json.dumps(members))
        with self.h.use_project("pd"):
            r = self.h.reg()
        self.assertEqual(r["agents"]["coder"]["provider"], "ollama")
        self.assertEqual(r["agents"]["reviewer"]["provider"], "claude")
        self.assertNotEqual(r["agents"]["coder"].get("model"), "deepseek-chat")

    def test_ui_project_preview_and_model_reset_source(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertIn("function pTeamChanged()", html)
        self.assertIn("pTeamPreview", html)
        self.assertIn("team_members: W.pTeamMembers", html)
        self.assertIn("项目 .+ 已创建", html)
        # 首次向导不再有团队成员厂商下拉（只建一个项目+总管），换厂商清旧模型的逻辑移到向导总管厂商
        self.assertIn("function wizProvChanged()", html)
        self.assertIn('fillWizardModel(p, "", null)', html)
        self.assertIn('fillProvider(keep)', html)


class BackupSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="snap-", dir=str(util.SAFE_BASE)))
        (self.tmp / "legacy-proto.git").mkdir()
        (self.tmp / "other.git").mkdir()
        (self.tmp / "legacy-proto.git" / "a").write_text("a")
        (self.tmp / "other.git" / "b").write_text("b")
        self.snap = util.load_module(util.ROOT / "tests" / "snapshot_dir.py")

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def test_only_legacy_repo_excluded(self):
        before = self.snap.snapshot(self.tmp, "legacy-proto.git")
        (self.tmp / "legacy-proto.git" / "new").write_text("x")
        self.assertEqual(before, self.snap.snapshot(self.tmp, "legacy-proto.git"))
        (self.tmp / "other.git" / "new").write_text("x")
        self.assertNotEqual(before, self.snap.snapshot(self.tmp, "legacy-proto.git"))


class MediumLow48Test(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        self.home = Path(tempfile.mkdtemp(prefix="home48-", dir=str(util.SAFE_BASE)))
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.home)
        self.ui = util.load_module(util.ROOT / "ui.py", env)

    def tearDown(self):
        util.safe_rmtree(self.root)
        util.safe_rmtree(self.home)

    def test_browse_rejects_sensitive_and_root(self):
        (self.home / ".ssh").mkdir()
        (self.root / "secret").mkdir()
        self.assertIn("error", self.ui.browse_dirs(str(self.home / ".ssh")))
        self.assertIn("error", self.ui.browse_dirs(str(self.root)))
        (self.home / "proj").mkdir()
        d = self.ui.browse_dirs(str(self.home))
        self.assertIn("proj", d["dirs"])
        self.assertEqual(self.ui.browse_dirs(str(self.home))["parent"], "")

    def test_browse_case_insensitive_sensitive_and_root(self):
        (self.home / ".SSH").mkdir()
        (self.home / "LIBRARY" / "KEYCHAINS").mkdir(parents=True)
        self.assertIn("error", self.ui.browse_dirs(str(self.home / ".SSH")))
        self.assertIn("error", self.ui.browse_dirs(str(self.home / "LIBRARY" / "KEYCHAINS")))
        self.assertIn("error", self.ui.browse_dirs(str(self.root).upper()))

    def test_browse_filters_symlink_out_of_roots(self):
        (self.home / "ok").mkdir()
        (self.home / "sym_etc").symlink_to("/etc")
        d = self.ui.browse_dirs(str(self.home))
        self.assertIn("ok", d["dirs"])
        self.assertNotIn("sym_etc", d["dirs"])

    def test_model_prose_not_misjudged(self):
        m = util.load_module(util.ROOT / "hubmodel.py")
        for txt in ("unknown model 的报错提示吧", "文档：当接口返回 model not found 时请换模型",
                    "我们修一下 invalid model 的提示"):
            self.assertEqual(m.detect("[hub] 启动标记 a\n" + txt, "a"), "", txt)
        self.assertTrue(m.detect("[hub] 启动标记 a\nAPI Error: 404 model not found", "a"))
        self.assertTrue(m.detect("[hub] 启动标记 a\ninvalid model: foo", "a"))

    def test_default_cwd_is_safe_without_hub_work(self):
        tmp, env = util.isolated_env()
        try:
            for k, v in env.items():
                os.environ[k] = v
            h = util.load_hub(env)
            h.HOME.mkdir(parents=True, exist_ok=True)
            run(h, "add", "a", "claude", "--model", "x")
            cwd = h.reg()["agents"]["a"]["cwd"]
            self.assertTrue(Path(cwd).is_dir())
            self.assertNotEqual(cwd, str(Path.home() / "demo-app"))
        finally:
            util.safe_rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
