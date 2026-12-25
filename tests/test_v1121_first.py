"""1.1.21 新用户三处：首页新建会话选项目且后端挡 hq；默认项目目录自动创建/白话报错；iTerm 打开失败白话。"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import util


class HqAddRejectedTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.env = env
        (self.root / "backup").mkdir(exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        (self.root / "state").mkdir(exist_ok=True)
        (self.root / "config.json").write_text(json.dumps({
            "tmp_dir": str(self.root / "tmp"), "backup_dir": str(self.root / "backup"),
            "watchdog": False, "notify": False, "quota_auto_resume": False}))
        hq = self.root / "projects" / "hq"
        for sub in ("state", "inbox", "log"):
            (hq / sub).mkdir(parents=True, exist_ok=True)
        (hq / "agents.json").write_text(json.dumps({"boss": "boss", "agents": {
            "boss": {"kind": "claude", "provider": "claude", "cwd": str(self.root)}}}))
        (hq / "tasks.json").write_text(json.dumps({"items": []}))
        (self.root / "projects.json").write_text(json.dumps({"projects": {
            "hq": {"name": "hq", "title": "大总管", "dir": str(hq), "session": "hub-hq", "status": "active"}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.calls = []

        def fake_sh(*a, **k):
            self.calls.append(list(a))
            return "已登记 writer（claude）。hub up writer 启动\nwriter: 新建会话"

        self.ui.sh = fake_sh

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.root)

    def test_panel_add_rejects_hq_with_plain_reason(self):
        msg = self.ui.action({"act": "add", "name": "writer", "provider": "claude",
                              "cwd": str(self.root)})
        self.assertTrue(msg.startswith("出错："), msg)
        self.assertIn("大总管", msg)
        self.assertEqual(self.calls, [], f"hq 项目不该调用 hub add：{self.calls}")

    def test_hub_cli_add_in_hq_is_untouched(self):
        work = Path(tempfile.mkdtemp(prefix="v1121hqadd-", dir=str(util.TMPBASE)))
        try:
            h = util.load_hub(self.env)
            h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
            h.cmd_add(["setup-helper", "claude", "--provider", "claude", "--cwd", str(work)])
            self.assertIn("setup-helper", h.reg()["agents"])
        finally:
            util.safe_rmtree(work)


class ProjectDirMessageTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.work = Path(tempfile.mkdtemp(prefix="v1121first-", dir=str(util.TMPBASE)))
        self.h = util.load_hub(env)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)
        util.safe_rmtree(self.work)

    def test_project_new_missing_dir_keeps_cli_hint(self):
        missing = self.work / "Projects" / "beta"
        with self.assertRaises(SystemExit) as c:
            self.h.CMDS["project"](["new", "beta", "--workdir", str(missing)])
        msg = str(c.exception)
        self.assertIn("工作目录不存在", msg)
        self.assertIn("--mkdir", msg)  # 命令行要留着；面板由 uiText 去掉

    def test_project_new_mkdir_still_creates_directory(self):
        missing = self.work / "Projects" / "beta2"
        self.h.CMDS["project"](["new", "beta2", "--workdir", str(missing), "--mkdir"])
        self.assertTrue(missing.is_dir())


@unittest.skipUnless(util.IS_DARWIN, "iTerm 打开失败提示仅 macOS")
class AttachOpenErrorTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp"),
                    "TERM_PROGRAM": None, "TMUX": None})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        util.safe_rmtree(self.tmp)

    def test_attach_open_failure_is_plain_and_includes_open_reason(self):
        reason = "Unable to find application named 'iTerm'"

        def fake_run(args, **kw):
            if args and args[0] == "open":
                if kw.get("check"):
                    raise subprocess.CalledProcessError(1, args, stderr=reason)
                return subprocess.CompletedProcess(args, 1, "", reason + "\n")
            return subprocess.CompletedProcess(args, 0, "", "")

        # subprocess 是全进程共用的模块，不恢复会让后面所有起子进程的测试拿到空结果
        self.addCleanup(setattr, subprocess, "run", subprocess.run)
        self.h.subprocess.run = fake_run
        with self.assertRaises(SystemExit) as c:
            self.h.cmd_attach(["--tabs"])
        msg = str(c.exception)
        self.assertIn("iTerm", msg)
        self.assertIn(reason, msg)
        self.assertNotIn("CalledProcessError", msg)
        self.assertNotIn("Traceback", msg)


if __name__ == "__main__":
    unittest.main()
