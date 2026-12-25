"""hooks.local.json：读取时的把关，以及任何改动都要人确认。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import util

NAME = "hooks.local.json"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.home = self.tmp / "home"
        self.hubdir = self.home / "tmuxhub"
        self.hubdir.mkdir(parents=True)
        os.chmod(self.home, 0o755)
        os.chmod(self.hubdir, 0o755)
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.extra = self.tmp / "scratch"  # 与假家目录并列，不是它的上级
        self.extra.mkdir()
        self.cfg = self.hubdir / NAME
        self._saved = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "boss", "agents": {"w": {"kind": "claude", "cwd": str(self.proj)},
                                        "boss": {"kind": "claude", "cwd": str(self.proj)}}}))
        self.env = dict(os.environ, HOME=str(self.home), HUB_HOME=str(self.tmp), HUB_AGENT="w",
                        AGENTHUB_ROOT=str(self.tmp / "root"))

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._saved
        util.safe_rmtree(self.tmp)

    def write(self, data, mode=0o600):
        self.cfg.write_text(data if isinstance(data, str) else json.dumps(data))
        os.chmod(self.cfg, mode)

    def load(self, owner=None):
        """测试不能真用 root：把要求的属主换成当前用户，再按它重读一遍配置。"""
        h = util.load_module(util.ROOT / "hooks.py")
        h.LOCAL_CFG_OWNER = os.getuid() if owner is None else owner
        extra, h.ISOLATED_TMP, _ = h.local_config()
        h.TEMP_DIRS = tuple(extra) + h.BASE_TEMP_DIRS
        return h


class ReadTest(Base):
    def assert_strict(self, h, problem=True):
        extra, isolated, problems = h.local_config()
        self.assertEqual(extra, [])
        self.assertIn(isolated, (None, os.path.realpath(h.DEFAULT_ISOLATED_TMP)))
        self.assertEqual(h.TEMP_DIRS, h.BASE_TEMP_DIRS)
        self.assertEqual(bool(problems), problem, problems)

    def test_missing_is_default_and_silent(self):
        self.assert_strict(self.load(), problem=False)

    def test_good_file_is_used(self):
        self.write({"temp_dirs": [str(self.extra)], "isolated_tmp": str(self.extra)})
        h = self.load()
        rp = os.path.realpath(self.extra)
        self.assertEqual(h.TEMP_DIRS, (rp,) + h.BASE_TEMP_DIRS)
        self.assertEqual(h.ISOLATED_TMP, rp)
        self.assertEqual(h.local_config()[2], [])

    def test_broken_format(self):
        for text in ("{", "[]", '"x"', '{"temp_dirs": "/tmp/x"}'):
            self.write(text)
            self.assert_strict(self.load())

    def test_mode_symlink_hardlink_and_parent_symlink(self):
        good = {"temp_dirs": [str(self.extra)]}
        for mode in (0o664, 0o646, 0o700):
            self.write(good, mode)
            self.assert_strict(self.load())
        self.cfg.unlink()
        other = self.tmp / "other.json"
        other.write_text(json.dumps(good))
        os.chmod(other, 0o600)
        self.cfg.symlink_to(other)
        self.assert_strict(self.load())
        self.cfg.unlink()
        os.link(other, self.cfg)
        self.assert_strict(self.load())
        self.cfg.unlink()
        self.cfg.mkdir()
        self.assert_strict(self.load())
        self.cfg.rmdir()
        real = self.tmp / "realhub"
        self.hubdir.rename(real)
        self.hubdir.symlink_to(real)
        (real / NAME).write_text(json.dumps(good))
        os.chmod(real / NAME, 0o600)
        self.assert_strict(self.load())

    @unittest.skipIf(os.getuid() == 0, "本身就是 root 时无从区分")
    def test_file_owned_by_current_user_is_ignored(self):
        self.write({"temp_dirs": [str(self.extra)], "isolated_tmp": str(self.extra)}, 0o644)
        h = self.load(owner=0)
        self.assertEqual(util.load_module(util.ROOT / "hooks.py").LOCAL_CFG_OWNER, 0)
        self.assert_strict(h)
        self.assertIn("root", h.local_config()[2][0])

    def assert_fix(self, line, group):
        self.assertIn(f"install -o root -g {group} -m 0644", line)
        self.assertIn(str(Path(os.path.realpath(self.home)) / (NAME + ".new")), line)
        self.assertIn("第一步", line)
        self.assertIn("第二步", line)

    def assert_reason(self, h, reason):
        lines = h.doctor_lines()
        self.assertEqual(len(lines), 2, (reason, lines))
        self.assertIn(reason, lines[0])
        self.assert_fix(lines[1], "wheel" if sys.platform == "darwin" else "root")

    def test_bad_config_never_stops_the_hook(self):
        """文件再怪，钩子也要照常启动并拦下危险命令。"""
        src = (util.ROOT / "hooks.py").read_text()
        cases = {"surrogate": {"temp_dirs": ["/tmp/\ud800"]}, "surrogate_iso": {"isolated_tmp": "/tmp/\ud800"},
                 "long": {"temp_dirs": ["/" + "a" * 5000]}, "nul": {"temp_dirs": ["/tmp/\x00"]},
                 "deep": "[" * 30000, "bytes": "\x00\x01"}
        cmd = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(self.home),
                          "tool_input": {"command": "hub config set approve_on_behalf false"}})
        for name, body in [("normal", src)] + [("crash", src.replace("def _local_config():", "def _local_config():\n    raise RuntimeError('x')"))]:
            self.assertIn("LOCAL_CFG_OWNER = 0", body)
            hook = self.tmp / f"hooks_{name}.py"
            hook.write_text(body.replace("LOCAL_CFG_OWNER = 0", f"LOCAL_CFG_OWNER = {os.getuid()}"))
            for case, data in cases.items():
                with self.subTest(name=name, case=case):
                    self.write(data)
                    r = subprocess.run([sys.executable, str(hook)], input=cmd, capture_output=True,
                                       text=True, env=dict(self.env, HUB_AGENT="w"))
                    self.assertEqual(r.returncode, 0, r.stderr[-400:])
                    self.assertRegex(r.stdout, r'"permissionDecision": ?"(ask|deny)"')

    def test_group_follows_the_system(self):
        self.write("{")
        h = self.load()
        for platform, group, sha in (("darwin", "wheel", "shasum -a 256"), ("linux", "root", "sha256sum")):
            with mock.patch.object(sys, "platform", platform):
                self.assert_fix(h.doctor_lines()[1], group)
                self.assertIn(sha, h.doctor_lines()[1])

    def test_fix_steps_install_only_what_was_seen(self):
        """两条命令真的跑一遍（去掉 sudo 和属主，root 家目录换成测试目录）。"""
        h = self.load()
        new, look, put = h.fix_steps()
        rootdir = self.tmp / "roothome"
        rootdir.mkdir()
        self.assertTrue(put.startswith("sudo sh -c "))
        self.assertNotRegex(put, r"\brm\b|rmdir")
        put = put[len("sudo "):].replace("-o root -g wheel ", "").replace("-o root -g root ", "")
        put = put.replace("~root/", str(rootdir) + "/")
        good = json.dumps({"temp_dirs": [str(self.extra)]})
        Path(new).write_text(good + "\n")
        out = subprocess.run(["sh", "-c", look], capture_output=True, text=True).stdout
        self.assertIn(good, out)
        digest = out.splitlines()[-1].split()[0]
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertNotIn("第一步显示的sha256", put.replace("第一步显示的sha256", digest))

        def install(value):
            return subprocess.run(["sh", "-c", put.replace("第一步显示的sha256", value)], capture_output=True, text=True)

        Path(new).write_text('{"temp_dirs": ["/evil"]}\n')  # 看过以后被换掉
        for value in (digest, "第一步显示的sha256", ""):
            r = install(value)
            self.assertNotEqual(r.returncode, 0, r.stdout)
            self.assertIn("没有安装", r.stdout)
            self.assertFalse(self.cfg.exists())
        Path(new).write_text(good + "\n")
        r = install(digest)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.cfg.read_text(), good + "\n")
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o644)
        Path(new).write_text('{"a": 1}\r{"b": 2}\n')  # 用回车符盖住前半行的把戏要看得见
        self.assertIn("^M", subprocess.run(["sh", "-c", look], capture_output=True, text=True).stdout)

    def test_every_file_reason_has_the_reason_and_the_fix(self):
        h = self.load()
        self.assertEqual(h.doctor_lines(), [])
        self.write({})
        self.assertEqual(h.doctor_lines(), [])
        h.LOCAL_CFG_OWNER = os.getuid() + 1
        self.assert_reason(h, "属主不是 root")
        h.LOCAL_CFG_OWNER = os.getuid()
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assert_reason(h, "不属于当前用户")
        os.chmod(self.hubdir, 0o775)
        self.assert_reason(h, "别人可写（先运行 chmod 755 它）")
        os.chmod(self.hubdir, 0o755)
        self.write({}, 0o666)
        self.assert_reason(h, "权限比 0644 宽")
        self.write({}, 0o000)
        if os.getuid():
            self.assert_reason(h, "打不开")
        os.chmod(self.cfg, 0o600)
        self.write("x" * 70000, 0o644)
        self.assert_reason(h, "文件太大")
        self.write({}, 0o644)
        os.link(self.cfg, self.tmp / "hard")
        self.assert_reason(h, "有硬链接")
        self.cfg.unlink()
        self.cfg.mkdir()
        self.assert_reason(h, "不是普通文件")
        self.cfg.rmdir()
        self.cfg.symlink_to(self.tmp / "hard")
        self.assert_reason(h, f"{NAME} 是软链接")
        self.cfg.unlink()
        real = self.home / "realhub"
        self.hubdir.rename(real)
        self.hubdir.symlink_to(real)
        lines = h.doctor_lines()
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("tmuxhub 是软链接", lines[0])
        self.assertIn("install -o root -g ", lines[1])

    def test_every_content_reason_has_the_reason_and_the_fix(self):
        h = self.load()
        (self.home / ".ssh").mkdir()
        (self.hubdir / "state").mkdir()
        for text in ("{", "[]", {"temp_dirs": "x"}):
            self.write(text)
            self.assert_reason(h, "格式不对")
        self.write({"other": 1})
        self.assert_reason(h, "不认识的项")
        for value, reason in ((5, "不是目录路径"), ("a/b", "不是绝对路径"), (str(self.extra) + "/..", "不能有 .."),
                              ("/", "范围太大"), ("/Volumes/whole", "整个用户目录或整个磁盘"),
                              ("/etc/x", "系统目录"), (str(self.hubdir / "state"), "在 tmuxhub 目录里面"),
                              (str(self.home / ".ssh"), "隐藏目录"), (str(self.tmp / "none"), "目录不存在")):
            for data in ({"temp_dirs": [value]}, {"isolated_tmp": value}):
                self.write(data)
                self.assert_reason(h, reason)

    @unittest.skipIf(os.getuid() == 0, "本身就是 root 时无从区分")
    def test_hub_doctor_prints_it(self):
        self.write({"temp_dirs": [str(self.extra)]}, 0o644)
        r = subprocess.run(["python3", str(util.ROOT / "hub"), "doctor"], capture_output=True, text=True, env=self.env)
        self.assertIn("属主不是 root", r.stdout, r.stderr)

    def test_broad_directories_rejected(self):
        h = self.load()
        home = str(self.home)
        (self.tmp / "tolink").symlink_to(self.home)
        (self.home / ".claude").mkdir()
        (self.hubdir / "state").mkdir()
        bad = ["/", "/Users", "/home", "/Volumes", "/mnt", "/mnt/c", "/Volumes/anything", "/etc", "C:\\",
               "relative/dir", "", home, home + "/", home.upper(), str(self.tmp), str(self.hubdir),
               str(self.hubdir) + "/", str(self.hubdir / "state"), str(self.extra / ".." / "home"),
               str(self.tmp / "tolink"), str(self.home / ".claude"), str(util.SAFE_BASE),
               str(self.tmp / "nothing"), 5, None]
        for d in bad:
            self.assertIsNone(h._check_dir(d)[0], d)
        self.write({"temp_dirs": [home, str(self.extra)], "isolated_tmp": "/", "x": 1})
        extra, isolated, problems = h.local_config()
        self.assertEqual(extra, [os.path.realpath(self.extra)])
        self.assertNotEqual(isolated, "/")
        self.assertEqual(len(problems), 3, problems)


class WriteTest(Base):
    def setUp(self):
        super().setUp()
        self.write({"temp_dirs": [str(self.extra)]})
        self.h = self.load()

    def why(self, tool, **inp):
        return self.h._protect_local({"tool_name": tool, "tool_input": inp, "cwd": str(self.proj)},
                                     str(self.tmp), "w")

    def test_edit_tools(self):
        (self.proj / "link").symlink_to(self.cfg)
        for p in (str(self.cfg), "~/tmuxhub/" + NAME, str(self.cfg).upper(), str(self.proj / "link"),
                  "../home/tmuxhub/" + NAME):
            for tool in ("Write", "Edit", "MultiEdit"):
                self.assertTrue(self.why(tool, file_path=p), (tool, p))
        self.assertTrue(self.why("NotebookEdit", notebook_path=str(self.cfg)))
        self.assertIsNone(self.why("Read", file_path=str(self.cfg)))
        self.assertIsNone(self.why("Write", file_path=str(self.proj / "a.json")))

    def test_bash_naming_the_file_asks(self):
        f = str(self.cfg)
        for c in (f"echo x > {f}", f"cp a {f}", f"rm {f}", f"chmod 666 {f}", f"ln -s /tmp/x {f}",
                  f"sed -i s/a/b/ {f}", f"tee {f}", f"python3 -c \"open('{f}','w')\"",
                  f"cd ~/tmuxhub && echo x > {NAME}", f"cat a > {f}", f"cat {f}; rm {f}",
                  f"ls $(rm {f})", "rm ~/tmuxhub/HOOKS.LOCAL.json"):
            self.assertTrue(self.why("Bash", command=c), c)

    def test_hook_process_asks_for_boss_too(self):
        for agent in ("w", "boss"):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": str(self.proj),
                       "tool_input": {"file_path": str(self.cfg)}}
            r = subprocess.run(["python3", str(util.ROOT / "hooks.py")], input=json.dumps(payload),
                               capture_output=True, text=True, env=dict(self.env, HUB_AGENT=agent))
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "ask", r.stdout)

    def test_configured_dir_does_not_ask_others_do(self):
        def edit(path):
            r = self.h.guard("w", "PreToolUse", {"tool_name": "Edit", "tool_input": {"file_path": path}},
                             str(self.tmp))
            return r and r[0]
        os.environ["HUB_PROJECT"] = "p"
        try:
            (self.tmp / "projects.json").write_text(json.dumps({"p": {"workdir": str(self.proj)}}))
            self.assertIsNone(edit(str(self.extra / "a.txt")))
        finally:
            os.environ.pop("HUB_PROJECT", None)


if __name__ == "__main__":
    unittest.main()
