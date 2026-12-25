import json
import os
import subprocess
import unittest
from pathlib import Path

import util


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.root = self.tmp / "install"
        self.bin = self.tmp / "bin"
        self.la = self.tmp / "la"

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def install(self, *extra):
        return subprocess.run(
            ["sh", str(util.ROOT / "install.sh"), "--root", str(self.root),
             "--bin-dir", str(self.bin), "--launchd-dir", str(self.la),
             "--no-register", "--skip-open", *extra],
            capture_output=True, text=True, env=dict(os.environ))

    def test_install_files_link_and_init(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        for f in ("hub", "ui.py", "ui.html", "providers.json", "HUB.md", "VERSION",
                  "README.md", "CHANGELOG.md", "install.sh", "run_tests.sh",
                  "hubprojects.py", "hubconfig.py", "hubmodel.py", "templates/teams.json"):
            self.assertTrue((self.root / f).exists(), f)
        self.assertTrue((self.root / "hub").stat().st_mode & 0o111)
        link = self.bin / "hub"
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), (self.root / "hub").resolve())
        # hq 项目与全局 config 已初始化
        self.assertTrue((self.root / "projects" / "hq" / "agents.json").exists())
        self.assertTrue((self.root / "config.json").exists())
        # plist 渲染到指定目录且指向安装根（launchd 仅 macOS）
        if util.IS_DARWIN:
            for n in ("local.tmuxhub.plist", "local.tmuxhub-ui.plist", "local.tmuxhub-deliverd.plist"):
                text = (self.la / n).read_text()
                self.assertIn(str(self.root), text)
            self.assertIn("--all", (self.la / "local.tmuxhub-deliverd.plist").read_text())
            ui_plist = (self.la / "local.tmuxhub-ui.plist").read_text()
            self.assertNotIn("__UI_PORT__", ui_plist)
            self.assertIn("<key>HUB_UI_PORT</key><string>", ui_plist)

    def test_reinstall_keeps_existing_config(self):
        self.assertEqual(self.install().returncode, 0)
        cfg_path = self.root / "config.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["backup_interval_min"] = 7
        cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(self.install().returncode, 0)
        self.assertEqual(json.loads(cfg_path.read_text())["backup_interval_min"], 7)

    def test_version(self):
        self.assertEqual(self.install().returncode, 0)
        r = subprocess.run(["env", "-u", "HUB_HOME", "-u", "HUB_PROJECT",
                            f"AGENTHUB_ROOT={self.root}", str(self.root / "hub"), "version"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn((util.ROOT / "VERSION").read_text().strip(), r.stdout)

    def test_migrate_legacy_option(self):
        legacy = self.tmp / "legacy"
        legacy.mkdir()
        sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        (legacy / "agents.json").write_text(json.dumps(
            {"boss": "a", "agents": {"a": {"kind": "claude", "session_id": sid}}}))
        (legacy / "tasks.json").write_text(json.dumps({"next": 1, "items": []}))
        r = self.install("--migrate-legacy", str(legacy), "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        copied = json.loads((self.root / "projects" / "main" / "agents.json").read_text())
        self.assertEqual(copied["agents"]["a"]["session_id"], sid)

    def test_refuses_root_install(self):
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", "/",
                            "--bin-dir", str(self.bin), "--launchd-dir", str(self.la),
                            "--no-register", "--skip-open"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("不能安装", r.stderr)


if __name__ == "__main__":
    unittest.main()
