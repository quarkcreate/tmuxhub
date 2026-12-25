"""1.4.1 点文件路径的小菜单：只有名单里的普通文档能打开；查询和打开用同一个判断。打开和显示都是替身。"""
import ctypes
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import util


class OpenFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        self.home = self.tmp / "fakehome"
        self.work = self.home / "work"
        self.work.mkdir(parents=True)
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ["HOME"] = str(self.home)
        os.environ["AGENTHUB_ROOT"] = str(self.tmp)
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(self.work)}}}))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.opened, self.shown = [], []
        for name, box in (("open_path", self.opened), ("reveal_path", self.shown)):
            p = mock.patch.object(self.ui.hubplat, name, lambda path, box=box: box.append(Path(path)) or True)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def make(self, name, data=b"x", mode=0o644):
        f = self.work / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(mode)
        return f

    def info(self, p):
        return self.ui.path_info(str(p), "w")

    def assert_refused(self, p):
        """查询说不能开，直接发打开请求也不开。"""
        self.assertFalse(self.info(p)["can_open"], p)
        self.assertNotEqual(self.ui.open_file(str(p), "w"), "已打开文件", p)
        self.assertEqual(self.opened, [], p)

    def test_documents_open_the_real_file(self):
        for name in ("a.pdf", "图片 一.PNG", "with space/说 明.md", "d.docx", "s.xlsx", "p.pptx", "v.mp4", "x.log", "j.json", "c.csv"):
            f = self.make(name)
            i = self.info(f)
            self.assertTrue(i["can_open"] and i["can_reveal"], name)
            self.assertEqual(i["path"], str(f.resolve()))
            self.assertEqual(self.ui.open_file(str(f), "w"), "已打开文件", name)
            self.assertEqual(self.opened[-1], f.resolve())

    def test_relative_path_uses_session_cwd(self):
        f = self.make("相对 路径.txt")
        self.assertEqual(self.ui.open_file("相对 路径.txt", "w"), "已打开文件")
        self.assertEqual(self.opened, [f.resolve()])

    def test_types_outside_the_list(self):
        for name in ("run.sh", "a.command", "b.tool", "c.terminal", "d.pkg", "e.dmg", "f.doc", "g.xls", "h.ppt",
                     "i.docm", "j.xlsm", "k.pptm", "l.svg", "m.html", "n.py", "o.js", "p.webloc", "q.scpt", "r.jar",
                     "s.lnk", "t.desktop", "noext", ".hidden", "u.pdf.", "v.pdf "):
            self.assert_refused(self.make(name))
            self.assertTrue(self.info(self.work / name)["can_reveal"], name)

    def test_executable_bit(self):
        for i, mode in enumerate((0o755, 0o744, 0o654, 0o645)):
            self.assert_refused(self.make(f"e{i}.txt", mode=mode))

    def test_symlink_is_judged_by_its_target(self):
        for i, target in enumerate((self.make("tool.sh", mode=0o755), self.make("plain"), self.make("x.txt", mode=0o755))):
            link = self.work / f"safe{i}.pdf"
            link.symlink_to(target)
            self.assert_refused(link)
        good = self.work / "ok-link.command"
        good.symlink_to(self.make("real.txt"))
        self.assertEqual(self.ui.open_file(str(good), "w"), "已打开文件")
        self.assertEqual(self.opened, [(self.work / "real.txt").resolve()], "打开的是真实文件，不是软链")

    def test_app_and_directories(self):
        (self.work / "Evil.app" / "Contents" / "MacOS").mkdir(parents=True)
        (self.work / "folder.pdf").mkdir()
        for p in (self.work / "Evil.app", self.work / "folder.pdf", self.work):
            self.assert_refused(p)

    def test_iwork_package(self):
        (self.work / "r.pages").mkdir()
        (self.work / "r.pages" / "Index.zip").write_bytes(b"x")
        (self.work / "bundle.numbers" / "Contents").mkdir(parents=True)
        (self.work / "bundle.numbers" / "Index.zip").write_bytes(b"x")
        (self.work / "empty.pages").mkdir()
        self.assertEqual(self.info(self.work / "r.pages")["can_open"], util.IS_DARWIN)
        real = self.work / "elsewhere"
        real.mkdir()
        for n, inner in enumerate(("Index", "Index.zip")):
            d = self.work / f"fake{n}.pages"
            d.mkdir()
            (d / inner).symlink_to(real if inner == "Index" else self.make("z.bin"))
        self.assert_refused_dirs(self.work / "bundle.numbers", self.work / "empty.pages",
                                 self.work / "fake0.pages", self.work / "fake1.pages")

    def assert_refused_dirs(self, *ps):
        for p in ps:
            self.assert_refused(p)

    def test_token_and_state_files(self):
        state = self.tmp / "state"
        state.mkdir(exist_ok=True)
        for p in (self.tmp / (".ui" + "_token"), state / "w.json", self.make("credentials.json"),
                  self.make("env-w.sh"), self.make("id.pem")):
            if not p.exists():
                p.write_text("x")
            self.assert_refused(p)
            self.assertFalse(self.info(p)["can_reveal"], p)
        link = self.work / "note.txt"
        link.symlink_to(state / "w.json")
        self.assert_refused(link)

        self.assertEqual(self.info(link)["path"], str(link), "不许显示的，不说软链指到哪")

    def test_control_characters(self):
        for name in ("a\nb.txt", "a\rb.pdf", "a\x7f.md"):
            self.assert_refused(self.make(name))

    def test_outside_home_and_volumes_rules_unchanged(self):
        i = self.info("/etc/hosts")
        self.assertFalse(i["can_open"] or i["can_reveal"])
        self.assertNotEqual(self.ui.open_file("/etc/hosts", "w"), "已打开文件")
        self.assertEqual(self.opened, [])

    def test_missing_file_only_copy(self):
        i = self.info("gone.pdf")
        self.assertEqual((i["ok"], i["exists"], i["can_open"], i["can_reveal"]), (False, False, False, False))
        self.assertEqual(i["path"], str(self.work / "gone.pdf"))
        self.assertEqual(self.ui.open_file("gone.pdf", "w"), "文件不存在或已移动")

    def test_unknown_session_and_bad_input(self):
        self.make("a.txt")
        for path, name in (("a.txt", "nobody"), ("", "w"), ("a\0.txt", "w"), ("x" * 5000, "w")):
            self.assertFalse(self.ui.path_info(path, name)["can_open"])
            self.ui.open_file(path, name)
        self.assertEqual(self.opened, [])

    def test_swapped_after_query(self):
        f = self.make("report.pdf")
        self.assertTrue(self.info(f)["can_open"])
        f.unlink()
        f.symlink_to(self.make("evil.sh", mode=0o755))
        self.assertNotEqual(self.ui.open_file(str(f), "w"), "已打开文件")
        self.assertEqual(self.opened, [])

    def test_swapped_between_the_two_checks(self):
        evil = self.make("evil.command", mode=0o755)
        for n, swap in enumerate((
                lambda f: (f.unlink(), f.symlink_to(evil)),
                lambda f: f.chmod(0o755),
                lambda f: os.replace(self.make("other.tmp"), f))):
            f = self.make(f"r{n}.pdf")
            real, calls = self.ui.judge_path, []

            def judge(path, name):
                out = real(path, name)
                calls.append(1)
                if len(calls) == 1:
                    swap(f)
                return out

            with mock.patch.object(self.ui, "judge_path", judge):
                self.assertEqual(self.ui.open_file(str(f), "w"), "文件刚刚变了，没有打开", n)
        self.assertEqual(self.opened, [])

    @unittest.skipUnless(util.IS_DARWIN, "Mac 才有替身和打开方式扩展属性")
    def test_mac_files_that_open_something_else(self):
        self.assert_refused(self.make("alias.pdf", b"book\0\0\0\0mark\0\0\0\0rest"))
        f = self.make("bound.txt")
        self.assertTrue(self.info(f)["can_open"])
        setx = ctypes.CDLL(None).setxattr
        setx.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
        self.assertEqual(setx(os.fsencode(f), b"com.apple.LaunchServices.OpenWith", b"x", 1, 0, 0), 0)
        self.assert_refused(f)

    @unittest.skipUnless(util.IS_DARWIN, "Mac 才查扩展属性")
    def test_mac_attribute_check_fails_closed(self):
        """查扩展属性出错（不是“没有这个属性”）时，按不能打开处理。"""
        f = self.make("a.txt")
        for err, refused in ((93, False), (13, True), (45, True), (5, True)):
            class Lib:
                def __init__(self, *a, **k):
                    self.getxattr = lambda *a: ctypes.set_errno(err) or -1
                    self.getxattr = type("F", (), {"__call__": staticmethod(self.getxattr)})()
            with mock.patch.object(ctypes, "CDLL", Lib):
                self.assertEqual(self.ui.hubplat.redirects_open(f), refused, err)

    def test_open_failure_and_action_route(self):
        f = self.make("a.txt")
        self.assertEqual(self.ui.action({"act": "open_file", "path": str(f), "name": "w"}), "已打开文件")
        with mock.patch.object(self.ui.hubplat, "open_path", lambda p: False):
            self.assertEqual(self.ui.open_file(str(f), "w"), "打开文件失败")

    def test_open_path_has_no_shell(self):
        plat = util.load_module(util.ROOT / "hubplat.py")
        seen = []
        with mock.patch.object(plat, "is_mac", lambda: True), \
                mock.patch.object(plat.subprocess, "run", lambda args, **kw: seen.append((args, kw)) or mock.Mock(returncode=0)):
            plat.open_path("/x/a b;$(id).txt")
        self.assertEqual(seen[0][0], ["open", "--", "/x/a b;$(id).txt"])
        self.assertFalse(seen[0][1].get("shell"))


class PathMenuBrowserTest(unittest.TestCase):
    def test_menu_in_real_chrome(self):
        chrome = util.chrome_path()
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not chrome.exists():
            self.skipTest("没有 Google Chrome")
        r = subprocess.run(["node", str(util.ROOT / "tests" / "browser" / "accept_v141_path_menu.js")], cwd=str(util.ROOT),
                           env=dict(os.environ, CHROME_BIN=str(chrome)), capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
