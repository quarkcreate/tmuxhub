import os
import subprocess
import unittest
from pathlib import Path

import util


class NoInitReadOnlyTest(unittest.TestCase):
    def setUp(self):
        self.tmp, _env = util.isolated_env()
        self.root = self.tmp / "empty-root"  # 故意不存在
        self.env = dict(os.environ)
        for k in ("HUB_HOME", "HUB_PROJECT", "HUB_SESSION", "HUB_TMUX_SOCKET"):
            self.env.pop(k, None)
        self.sock = f"t{os.getpid()}-m31"
        self.env["HUB_TMUX_SOCKET"] = self.sock
        self.env["AGENTHUB_ROOT"] = str(self.root)
        self.env["HUB_AGENT"] = "tester"

    def tearDown(self):
        try:
            subprocess.run(["tmux", "-L", self.sock, "kill-server"], capture_output=True)
        except OSError:
            pass
        util.safe_rmtree(self.tmp)

    def hub(self, *args, timeout=20):
        return subprocess.run([str(util.ROOT / "hub"), *args], capture_output=True,
                              text=True, env=self.env, timeout=timeout)

    def test_read_only_commands_do_not_create_root(self):
        cmds = [("version",), ("doctor",), ("config", "get"), ("project", "ls"),
                ("status", "--all"), (), ("--help",), ("nosuchcmd",), ("ls",), ("inbox",),
                ("task", "ls"), ("provider", "ls")]
        for c in cmds:
            r = self.hub(*c)
            self.assertFalse(self.root.exists(), f"{c} 创建了 {self.root}\n{r.stdout}{r.stderr}")

    def test_help_prints_version(self):
        r = self.hub("--help")
        self.assertIn("tmuxhub " + (util.ROOT / "VERSION").read_text().strip(), r.stdout)
        self.assertFalse(self.root.exists())

    def test_detect_does_not_create_root(self):
        r = self.hub("detect", timeout=30)
        self.assertFalse(self.root.exists(), r.stdout + r.stderr)

    def test_init_explicitly_creates_hq(self):
        r = self.hub("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "projects" / "hq" / "agents.json").exists())
        self.assertTrue((self.root / "config.json").exists())

    def test_project_new_does_not_init_hq(self):
        r = self.hub("project", "new", "p1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "projects" / "p1" / "agents.json").exists())
        self.assertFalse((self.root / "projects" / "hq").exists())  # 不隐式建 hq

    def test_mutating_command_initializes_hq(self):
        r = self.hub("task", "add", "T")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "projects" / "hq" / "agents.json").exists())


if __name__ == "__main__":
    unittest.main()
