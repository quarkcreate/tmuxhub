"""#1.3.0 改名 tmuxhub：安装目录怎么认、老安装升级不变样、钩子同时护住新旧两条路径。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import util

T = ".ui_" + "token"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="nm-")))
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "h"
        self.home.mkdir()
        self.old, self.new = self.home / "agenthub", self.home / "tmuxhub"

    def mark(self, d):
        d.mkdir(exist_ok=True)
        (d / "projects.json").write_text('{"projects": {}}')


class FindRoot(Base):
    def test_rule_is_the_same_everywhere(self):
        """hubroot、hooks、install.sh 三处各写了一份，四种情况必须给出同一个答案。"""
        hr = util.load_module(util.ROOT / "hubroot.py")
        hk = util.load_module(util.ROOT / "hooks.py")
        text = (util.ROOT / "install.sh").read_text()
        funcs = text[text.index("is_install() {"):text.index("real_dir() {")]
        self.assertIn(funcs, (util.ROOT / "bootstrap.sh").read_text())

        def ask():
            sh = subprocess.run(["sh", "-c", funcs + "\ndefault_root"], env=dict(os.environ, HOME=str(self.home)),
                                capture_output=True, text=True).stdout
            got = {str(hr.default_root(self.home)), hk._default_root(str(self.home)), sh}
            self.assertEqual(len(got), 1, got)
            return got.pop()
        self.assertEqual(ask(), str(self.new))
        self.mark(self.old)
        self.assertEqual(ask(), str(self.old))
        self.new.mkdir()  # 只是 git clone 下来的源码
        (self.new / "install.sh").write_text("")
        self.assertEqual(ask(), str(self.old))
        self.mark(self.new)
        self.assertEqual(ask(), str(self.new))
        self.assertEqual(hr.MARKERS, hk.ROOT_MARKERS)

    def test_env_names(self):
        hr = util.load_module(util.ROOT / "hubroot.py")
        a, b = str(self.tmp / "a"), str(self.tmp / "b")
        self.assertEqual(str(hr.find_root({"TMUXHUB_ROOT": a})), a)
        self.assertEqual(str(hr.find_root({"AGENTHUB_ROOT": b})), b)
        self.assertEqual(str(hr.find_root({"TMUXHUB_ROOT": a, "AGENTHUB_ROOT": a})), a)
        with self.assertRaises(SystemExit) as c:
            hr.find_root({"TMUXHUB_ROOT": a, "AGENTHUB_ROOT": b})
        self.assertIn("指向不同目录", str(c.exception))
        self.mark(self.new)
        os.symlink("tmuxhub", self.old)  # 搬过家：旧路径是链接，算同一个
        self.assertEqual(hr.find_root({"TMUXHUB_ROOT": str(self.new), "AGENTHUB_ROOT": str(self.old)}), self.new)

    def test_conflict_stops_hub_before_touching_anything(self):
        a, b = self.tmp / "a", self.tmp / "b"
        r = subprocess.run([sys.executable, str(util.ROOT / "hub"), "init"], capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(self.home), TMUXHUB_ROOT=str(a), AGENTHUB_ROOT=str(b)))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("指向不同目录", r.stderr)
        self.assertFalse(a.exists() or b.exists())


class Install(Base):
    def install(self, *args, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_", "TMUXHUB_"))}
        env.update(HOME=str(self.home), HUB_BACKUP_DIR=str(self.tmp / "bk"), HUB_TMP_DIR=str(self.tmp / "t"), HUB_LANG="zh", **extra)
        env.pop("XDG_CONFIG_HOME", None)
        return subprocess.run(["sh", str(util.ROOT / "install.sh"), "--no-register", "--skip-open", *args],
                              env=env, capture_output=True, text=True, timeout=90)

    def units(self):
        d = self.home / ("Library/LaunchAgents" if sys.platform == "darwin" else ".config/systemd/user")
        return {f.name: f.read_text() for f in d.iterdir()} if d.is_dir() else {}

    def test_fresh_install_uses_new_name(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.new / "projects.json").is_file())
        self.assertFalse(self.old.exists())
        self.assertEqual(os.readlink(self.home / ".local/bin/hub"), str(self.new / "hub"))
        u = self.units()
        self.assertEqual(len(u), 3)
        for n, s in u.items():
            self.assertNotIn("agenthub", n)
            self.assertNotIn("__", s.replace("__pycache__", ""))
            self.assertIn("TMUXHUB_ROOT", s)
            self.assertNotIn(str(self.old), s)

    def test_old_install_upgrades_in_place(self):
        """老安装升级：目录、服务名都不变，也不会多出一套新名字的服务。"""
        self.mark(self.old)
        mac = sys.platform == "darwin"
        d = self.home / ("Library/LaunchAgents" if mac else ".config/systemd/user")
        d.mkdir(parents=True)
        old_ui = d / ("local.agenthub-ui.plist" if mac else "agenthub-ui.service")
        old_ui.write_text(
            f'<plist version="1.0"><dict><key>EnvironmentVariables</key><dict><key>AGENTHUB_ROOT</key>'
            f'<string>{self.old}</string></dict></dict></plist>' if mac else
            f"[Service]\nEnvironment=AGENTHUB_ROOT={self.old}\n")
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.new.exists())
        u = self.units()
        self.assertEqual(sorted(u), sorted(
            f"local.agenthub{b}.plist" if mac else f"agenthub{b}.service" for b in ("", "-ui", "-deliverd")))
        for n, s in u.items():
            self.assertIn(str(self.old), s)
            if mac:
                self.assertIn(f"<string>{n[:-6]}</string>", s, "服务标识要和文件名一致")
            self.assertNotIn("tmuxhub-ui.service", s)

    def test_refuses_second_install_and_source_in_place(self):
        self.mark(self.old)
        r = self.install("--root", str(self.new))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("没有另装一份", r.stderr)
        self.assertFalse((self.new / "hub").exists())
        for odd in (f"{self.new}/", f"{self.home}/./tmuxhub", f"{self.home}//tmuxhub//"):
            r = self.install("--root", odd)
            self.assertNotEqual(r.returncode, 0, odd)
            self.assertFalse((self.new / "hub").exists(), odd)

    def test_source_cloned_into_install_dir(self):
        import shutil
        shutil.copytree(util.ROOT, self.new, ignore=shutil.ignore_patterns(".git", "tests", "__pycache__"))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_", "TMUXHUB_"))}
        r = subprocess.run(["sh", str(self.new / "install.sh"), "--no-launchd"], env=dict(env, HOME=str(self.home), HUB_LANG="zh"),
                           capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("源码就在安装目录里", r.stderr)
        self.assertFalse((self.new / "projects.json").exists())


class HooksGuardBothPaths(Base):
    """搬家后，已在跑的会话启动时带的禁读规则只写着旧的真实路径，新路径要靠钩子拦。"""

    def setUp(self):
        super().setUp()
        self.mark(self.new)
        os.symlink("tmuxhub", self.old)
        self.hq = self.old / "projects" / "hq"  # 老会话环境里都是旧路径
        (self.hq / "state").mkdir(parents=True)
        (self.new / T).write_text("x")
        env = {"HOME": str(self.home), "AGENTHUB_ROOT": str(self.old), "HUB_HOME": str(self.hq), "HUB_PROJECT": "hq"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("TMUXHUB_ROOT", None)
        self.hk = util.load_module(util.ROOT / "hooks.py")
        (self.hq / "agents.json").write_text(json.dumps({"agents": {"w": {"kind": "claude"}}}))

    def ask(self, tool, **inp):
        return self.hk.guard("w", "PreToolUse", {"tool_name": tool, "tool_input": inp}, str(self.hq))

    def test_read_denied_by_either_path(self):
        for d in (self.old, self.new):
            for f in (d / T, d / "projects/hq/state/key_result.json", d / "projects/hq/state/env-w.sh"):
                got = self.ask("Read", file_path=str(f))
                self.assertTrue(got and got[0] == "deny", f)

    def test_bash_asks_by_either_name(self):
        for d in ("~/agenthub", "~/tmuxhub", "$HOME/tmuxhub", str(self.old), str(self.new)):
            got = self.ask("Bash", command=f"cat {d}/{T}")
            self.assertTrue(got and got[0] in ("ask", "deny"), d)

    def test_local_list_protected_by_either_path(self):
        for d in ("~/agenthub", "~/tmuxhub", str(self.new)):
            got = self.ask("Write", file_path=f"{d}/hooks.local.json", content="{}")
            self.assertTrue(got and got[0] in ("ask", "deny"), d)
        self.assertEqual(self.hk.local_config_path(), str(self.new / "hooks.local.json"))


if __name__ == "__main__":
    unittest.main()
