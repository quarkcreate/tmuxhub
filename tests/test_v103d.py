"""1.0.3-C2：codex 启动/恢复带沙箱可写目录（临时目录 + 项目数据目录，不含家目录）。"""
import json
import os
import shlex
import unittest
from pathlib import Path

import util


class CodexSandboxTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp dir")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        cfg = self.h.hubconfig.load()
        self.tmp = self.root / "tmp dir"     # 故意带空格，验证 shell 引号
        cfg.update(tmp_dir=str(self.tmp), backup_dir=str(self.root / "backup"))
        self.h.hubconfig.save(cfg)
        self.tmp.mkdir()
        (self.root / "backup").mkdir()
        self.h.save(self.h.AGENTS, {"boss": "worker", "agents": {
            "worker": {"kind": "codex", "provider": "codex", "model": "gpt-6.2",
                       "cwd": str(self.root / "proj")}}})

    def tearDown(self):
        util.safe_rmtree(self.root)

    def _agent(self, sid=None):
        a = {"kind": "codex", "provider": "codex", "model": "gpt-6.2",
             "cwd": str(self.root / "proj")}
        if sid:
            a["session_id"] = sid
        return a

    def _roots(self, cmd):
        parts = shlex.split(cmd)
        vals = [parts[i + 1] for i, p in enumerate(parts[:-1])
                if p == "-c" and parts[i + 1].startswith("sandbox_workspace_write.writable_roots=")]
        self.assertEqual(len(vals), 1, cmd)
        return json.loads(vals[0].split("=", 1)[1]), parts

    def test_new_codex_session_has_both_writable_roots_and_no_home(self):
        cmd = self.h.build_launch("worker", self._agent())
        roots, parts = self._roots(cmd)
        self.assertIn("-s", parts)
        self.assertEqual(parts[parts.index("-s") + 1], "workspace-write")
        self.assertEqual(roots, [os.path.realpath(self.tmp), os.path.realpath(self.h.HOME)])
        self.assertNotIn("--add-dir", parts)
        self.assertNotIn(os.path.realpath(Path.home()), roots)

    def test_resume_codex_session_has_same_sandbox_args(self):
        sid = "01a287d3-46ae-7500-9719-c482fed43f01"
        cmd = self.h.build_launch("worker", self._agent(sid))
        roots, parts = self._roots(cmd)
        self.assertIn("resume", parts)
        self.assertIn(sid, parts)
        self.assertEqual(parts[parts.index("-s") + 1], "workspace-write")
        self.assertEqual(roots, [os.path.realpath(self.tmp), os.path.realpath(self.h.HOME)])
        self.assertNotIn("--add-dir", parts)

    def test_home_directory_is_never_a_writable_root(self):
        real_tmp_dir = self.h.hubconfig.tmp_dir
        self.h.hubconfig.tmp_dir = lambda: str(Path.home())
        try:
            roots, parts = self._roots(self.h.build_launch("worker", self._agent()))
        finally:
            self.h.hubconfig.tmp_dir = real_tmp_dir
        self.assertEqual(roots, [os.path.realpath(self.h.HOME)])
        self.assertNotIn(os.path.realpath(Path.home()), roots)
        self.assertNotIn(Path.home().name, roots)


if __name__ == "__main__":
    unittest.main()
