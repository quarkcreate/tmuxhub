"""1.4.2 拖文件的后台部分：按名字/大小/时间找回原文件（mdfind 全用替身），找不到时的副本上传规则。"""
import http.client
import json
import os
import sys
import threading
import time
import unicodedata
import shutil
import subprocess
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import util

NFC = lambda s: unicodedata.normalize("NFC", s)
NFD = lambda s: unicodedata.normalize("NFD", s)


class Base(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        self.tmp, env = util.isolated_env()
        self.addCleanup(util.safe_rmtree, self.tmp)
        self.home = self.tmp / "fakehome"
        self.work = self.home / "work"
        self.work.mkdir(parents=True)
        self.tmpdir = self.tmp / "tmpdir"
        self.tmpdir.mkdir()
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ.update(HOME=str(self.home), AGENTHUB_ROOT=str(self.tmp), HUB_TMP_DIR=str(self.tmpdir))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.plat = self.ui.hubplat
        self.patch(self.plat, "is_mac", lambda: True)
        self.terms, self.index, self.status = [], [], "ok"
        self.patch(self.plat, "spotlight_names", self.spotlight)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def spotlight(self, term, timeout):
        self.terms.append(term)
        self.assertGreater(timeout, 0)
        return self.status, list(self.index) if self.status == "ok" else []

    def make(self, rel, data=b"hello", ns=1_700_000_000_123_456_789, index=True):
        f = self.work / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        os.utime(f, ns=(ns, ns))
        if index:
            self.index.append(str(f))
        return f

    def find(self, name, size=5, mtime=1_700_000_000_123):
        return self.ui.find_dropped_file(name, size, mtime)

    def reason(self, *a, **kw):
        r = self.find(*a, **kw)
        self.assertEqual(r["found"], r["reason"] == "found")
        if not r["found"]:
            self.assertEqual(r["path"], "")
        self.assertTrue(r["message"])
        return r["reason"]


class FindTest(Base):
    def test_unique_match_returns_real_path(self):
        f = self.make("报告 最终版.pdf")
        r = self.find("报告 最终版.pdf")
        self.assertEqual((r["ok"], r["found"], r["path"]), (True, True, str(f.resolve())))

    def test_size_and_time_must_both_match(self):
        self.make("a.txt")
        self.assertEqual(self.reason("a.txt", size=6), "none")
        self.assertEqual(self.reason("a.txt", mtime=1_700_000_000_125), "none")
        self.assertEqual(self.reason("a.txt", mtime=1_700_000_001_123), "none")
        for ms in (1_700_000_000_122, 1_700_000_000_123, 1_700_000_000_124, "1700000000123.456"):
            self.assertEqual(self.reason("a.txt", mtime=ms), "found", ms)

    def test_name_is_compared_whole_and_case_sensitive(self):
        self.make("notes.txt.bak")
        self.make("Notes.txt")
        self.make("my notes.txt")
        self.assertEqual(self.reason("notes.txt"), "none")

    def test_two_identical_files_are_ambiguous(self):
        self.make("one/a.txt")
        self.make("two/a.txt")
        self.assertEqual(self.reason("a.txt"), "multiple")

    def test_refused_twin_still_counts(self):
        # 一个在敏感目录、一个在普通目录：拖的可能是前者，不能把后者当成它
        self.make(".ssh/a.txt")
        self.make("plain/a.txt")
        self.assertEqual(self.reason("a.txt"), "multiple")

    def test_hardlink_is_two_places(self):
        a = self.make("one/a.txt")
        (self.work / "two").mkdir()
        os.link(a, self.work / "two" / "a.txt")
        self.index.append(str(self.work / "two" / "a.txt"))
        self.assertEqual(self.reason("a.txt"), "multiple")

    def test_same_result_twice_is_one(self):
        f = self.make("a.txt")
        self.index.append(str(f))
        self.assertEqual(self.reason("a.txt"), "found")

    def test_symlinks_directories_and_missing_are_skipped(self):
        real = self.make("real/target.txt", index=False)
        link = self.work / "a.txt"
        link.symlink_to(real)
        (self.work / "d" / "a.txt").mkdir(parents=True)
        self.index += [str(link), str(self.work / "d" / "a.txt"), str(self.work / "gone" / "a.txt")]
        self.assertEqual(self.reason("a.txt"), "none")

    def test_sensitive_and_state_locations_are_not_returned(self):
        for rel in (".ssh/a.txt", ".aws/a.txt", "proj/.env", "k/server.pem", "k/token"):
            self.index.clear()
            f = self.make(rel)
            self.assertEqual(self.reason(f.name), "not_allowed", rel)
        for d in (self.tmp / "state", self.tmp / "projects" / "alpha" / "state"):
            d.mkdir(parents=True)
            (d / "s.txt").write_bytes(b"hello")
            os.utime(d / "s.txt", ns=(1_700_000_000_123_000_000,) * 2)
            self.index[:] = [str(d / "s.txt")]
            self.ui.MULTI = True
            self.ui.projects.ROOT = self.tmp
            self.assertEqual(self.reason("s.txt"), "not_allowed", d)

    def test_newline_anywhere_in_path_is_not_returned(self):
        self.make("evil\n/a.txt")
        self.assertEqual(self.reason("a.txt"), "not_allowed")

    def test_chinese_and_accent_forms(self):
        for disk, asked in ((NFD("résumé-パ.txt"), NFC("résumé-パ.txt")),
                            (NFC("café-ガ.txt"), NFD("café-ガ.txt"))):
            self.index.clear()
            self.terms.clear()
            f = self.make(disk)
            r = self.find(asked)
            self.assertEqual(r["reason"], "found", asked)
            self.assertEqual(NFC(r["path"]), NFC(str(f.resolve())))
            self.assertEqual(len(self.terms), 1)
            self.assertIn(self.terms[0], NFC(asked))  # 这一段两种写法下一样
            self.assertIn(self.terms[0], NFD(asked))

    def test_search_term_samples(self):
        # 空串 = 太泛，不查
        for name, term in (("报告(1).docx", "报告"), ("报告（终稿）.pdf", "报告"), ("合同【甲方】.docx", "合同"),
                           ("截图[2].png", "截图"), ("photo (1).jpg", "photo "), ("IMG_1234.jpg", "IMG_1234.jpg"),
                           ("résumé.pdf", "sum"), ("한글.txt", ""), ("a(1).png", ""), ("1.txt", "1.txt"),
                           ("zq1-café-ガ.txt", "zq1-caf"), ("résumé 2026.pdf", " 2026.pdf"),
                           ("中文报告.txt", "中文报告.txt"), ("한글 notes.txt", " notes.txt"),
                           ("x" * 100 + ".txt", "xxx"), ("report -old.txt", "report "),
                           ("a - final draft -v2.txt", "final draft "), ("well-known file.txt", "well-known file.txt"),
                           ("(1).docx", ""), ("【】.pdf", ""), ("é.pdf", ""), ("ab(1).png", ""), ("abc(1).png", "abc"),
                           ("报(1).docx", ""), ("café1.txt", "caf"), ("Makefile", "Makefile"), ("ab", ""),
                           (".bashrc", ".bashrc"), ("***", ""), ("()", ""), ("-", ""), ("a.tar.gz", "a.tar.gz"),
                           ("_" * 40 + "abc(1)", "abc")):
            for form in (NFC, NFD):
                self.assertEqual(self.ui._search_term(form(name)).lstrip(" "), term.lstrip(" "), (name, form(name)))

    def test_search_term_is_short_for_wide_characters(self):
        cjk = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉"
        abc = "abcdefghijklmnopqrstuvwxyz0123456789"
        for name, term in ((cjk + ".txt", cjk[:12]), (cjk[:12] + ".txt", cjk[:12] + ".txt"),
                           (cjk[:12] + "abc.txt", cjk[:12] + "abc.txt"), (abc + ".txt", abc[:32]),
                           (abc[:20] + cjk + ".txt", abc[:20] + cjk[:12]), (abc[:25] + cjk + ".txt", abc[:25] + cjk[:7]),
                           (cjk[:6] + " " + cjk[6:], cjk[:6] + " " + cjk[6:12]), ("カタカナ" * 5, ("カタカナ" * 5)[:12])):
            self.assertEqual(self.ui._search_term(name), term, name)
            self.assertEqual(self.ui._search_term(name, True), term, name)

    def test_long_runs_of_one_character_are_cut(self):
        for name, term in (("长" * 70 + ".txt", "长长长"), ("哈哈哈.txt", "哈哈哈.txt"), ("哈哈哈哈.txt", "哈哈哈"),
                           ("IMG_0000.jpg", "IMG_000"), ("aaaaaaaa项目总结.docx", "项目总结.docx"), ("abababab.txt", "abababab.txt"),
                           ("周报" + " " * 8 + "定稿.txt", "定稿.txt"), ("a" * 40, "aaa"), ("!!!!.txt", ""),
                           ("长长长长.txt", "长长长")):
            self.assertEqual(self.ui._search_term(name).strip(), term, name)
        for name in ("长" * 70 + ".txt", "x" * 100, "啊" * 40 + "0" * 40):
            self.terms.clear()
            self.reason(name)
            for t in self.terms:
                self.assertNotRegex(t, r"(.)\1\1\1", name)

    def test_cut_term_still_finds_only_the_exact_name(self):
        name = "长" * 20 + "季度经营分析与下一步工作安排汇报材料.docx"
        f = self.make(name)
        self.make("长" * 19 + "季度经营分析与下一步工作安排汇报材料.docx")
        r = self.find(name)
        self.assertEqual((r["reason"], r["path"]), ("found", str(f.resolve())))
        self.assertLessEqual(sum(c > "\x7f" for c in self.terms[0]), 12)

    def test_generic_names_do_not_search_or_pause(self):
        self.status = "timeout"  # 真去查了就会超时并停用
        for name in ("한글.txt", "a(1).png", "(1).docx", "***", "()", "-"):
            for form in (NFC, NFD):
                self.assertEqual(self.reason(form(name)), "none", name)
        self.assertEqual((self.terms, self.ui._FIND_PAUSE["until"]), ([], 0.0))

    def test_samples_are_found_in_both_forms(self):
        for name in ("报告(1).docx", "报告（终稿）.pdf", "合同【甲方】.docx", "截图[2].png", "photo (1).jpg",
                     "IMG_1234.jpg", "résumé.pdf", "1.txt"):
            for disk, asked in ((NFC, NFD), (NFD, NFC), (NFC, NFC), (NFD, NFD)):
                self.index.clear()
                self.terms.clear()
                f = self.make(disk(name))
                self.assertEqual(self.reason(asked(name)), "found", name)
                self.assertIn(self.terms[0], disk(name))
                f.unlink()

    def test_query_syntax_never_reaches_mdfind(self):
        for name in ('say "hi".txt', "it's.txt", "abc*def?.txt", "back\\slash.txt", "x (1) & y == z.txt",
                     "-rf.txt", "- - flag.txt", "kMDItemFSName == '*'.txt", "$(ident);`ls`|.txt"):
            self.index.clear()
            self.terms.clear()
            self.make(name)
            self.assertEqual(self.reason(name), "found", name)
            for t in self.terms:
                self.assertNotRegex(t, r"""["'*?\\()&=$`;|<>!\n]""", name)
                self.assertFalse(t.startswith(("-", " ")), (name, t))
                self.assertNotIn(" -", t, name)

    def test_names_that_cannot_be_searched(self):
        for name in ("", ".", "..", "a/b", "a\nb", "a\0b", "a\x7fb", "x" * 256, "\udcff.txt"):
            self.assertEqual(self.reason(name), "bad_name", repr(name))
        self.assertEqual(self.terms, [])

    def test_bad_numbers(self):
        for size, mtime in (("", 1), ("a", 1), (-1, 1), (1, ""), (1, "nan"), (1, "inf"), ("1.5", 1)):
            self.assertEqual(self.reason("a.txt", size=size, mtime=mtime), "bad_request", (size, mtime))
        self.assertFalse(self.find("a.txt", size="", mtime=1)["ok"])

    def test_failures_report_a_reason(self):
        self.make("a.txt")
        self.status = "unavailable"
        self.assertEqual(self.reason("a.txt"), "unavailable")
        self.assertEqual(self.reason("a.txt"), "unavailable")
        self.assertEqual(len(self.terms), 2)  # 出错不停用
        self.status = "ok"
        self.patch(self.ui, "FIND_MAX_NAMED", 0)
        self.assertEqual(self.reason("a.txt"), "too_many")

    def test_two_seconds_cover_query_and_checking(self):
        self.make("a.txt")
        now, given = [1000.0], []
        self.patch(self.ui.time, "monotonic", lambda: now[0])

        def slow(term, timeout):
            given.append(timeout)
            now[0] += 2.5  # 查是查到了，但两秒用完了
            return "ok", list(self.index)

        self.patch(self.plat, "spotlight_names", slow)
        self.assertEqual(self.reason("a.txt"), "timeout")
        self.assertEqual(given, [2.0])
        self.assertEqual(self.ui._FIND_PAUSE["until"], 0.0)  # 不是 mdfind 超时，不停用

    def test_timeout_pauses_for_ten_minutes(self):
        self.make("a.txt")
        now = [1000.0]
        self.patch(self.ui.time, "monotonic", lambda: now[0])
        self.status = "timeout"
        self.assertEqual(self.reason("a.txt"), "timeout")
        self.status = "ok"
        for t in (1000.0, 1599.0):
            now[0] = t
            r = self.find("a.txt")
            self.assertEqual((r["reason"], r["message"]), ("paused", "Spotlight 暂时没有响应"))
        self.assertEqual(len(self.terms), 1)
        now[0] = 1600.0
        self.assertEqual(self.reason("a.txt"), "found")

    def test_second_query_is_not_started_while_one_runs(self):
        self.make("a.txt")
        inside, go, calls, got = threading.Event(), threading.Event(), [], []

        def slow(term, timeout):
            calls.append(term)
            inside.set()
            go.wait(5)
            return "ok", list(self.index)

        self.patch(self.plat, "spotlight_names", slow)
        first = threading.Thread(target=lambda: got.append(self.find("a.txt")["reason"]))
        first.start()
        self.assertTrue(inside.wait(5))
        self.assertEqual(self.reason("a.txt"), "busy")
        go.set()
        first.join(5)
        self.assertEqual((got, len(calls)), (["found"], 1))
        self.assertEqual(self.reason("a.txt"), "found")  # 前一个完了就能查

    def test_not_mac_does_not_search(self):
        self.patch(self.plat, "is_mac", lambda: False)
        self.assertEqual(self.reason("a.txt"), "not_mac")
        self.assertEqual(self.terms, [])

    def test_content_is_not_read(self):
        self.make("a.txt")
        import builtins
        real_open, real_os_open = builtins.open, os.open

        def guard(real):
            def inner(path, *a, **kw):
                self.assertNotIn(str(self.work), str(path))
                return real(path, *a, **kw)
            return inner

        with mock.patch.object(builtins, "open", guard(real_open)), mock.patch.object(os, "open", guard(real_os_open)):
            self.assertEqual(self.reason("a.txt"), "found")


class FolderAndSecondsTest(Base):
    """1.4.3：文件夹也查（只比名字和修改时间）；浏览器只给到整秒时比到秒。"""
    NS = 1_700_000_000_987_654_321
    SEC, MS = 1_700_000_000_000, 1_700_000_000_987

    def folder(self, rel, ns=NS, index=True):
        d = self.work / rel
        d.mkdir(parents=True, exist_ok=True)
        os.utime(d, ns=(ns, ns))
        if index:
            self.index.append(str(d))
        return d

    def dir_reason(self, name, mtime=MS):
        r = self.ui.find_dropped_file(name, "", mtime, True)
        self.assertEqual(r["found"], r["reason"] == "found")
        if not r["found"]:
            self.assertEqual(r["path"], "")
        return r["reason"]

    def test_whole_second_time_matches_to_the_second(self):
        self.make("a.txt", ns=self.NS)
        self.assertEqual(self.reason("a.txt", mtime=self.SEC), "found")
        self.assertEqual(self.reason("a.txt", mtime=str(self.SEC)), "found")
        for other in (self.SEC - 1000, self.SEC + 1000):
            self.assertEqual(self.reason("a.txt", mtime=other), "none", other)
        self.assertEqual(self.reason("a.txt", size=6, mtime=self.SEC), "none")

    def test_millisecond_time_is_still_strict(self):
        self.make("a.txt", ns=self.NS)
        for ms in (self.MS - 1, self.MS, self.MS + 1):
            self.assertEqual(self.reason("a.txt", mtime=ms), "found", ms)
        for ms in (self.MS - 2, self.MS + 2, self.SEC + 1, self.SEC + 500):
            self.assertEqual(self.reason("a.txt", mtime=ms), "none", ms)

    def test_two_files_in_the_same_second(self):
        self.make("one/a.txt", ns=1_700_000_000_111_000_000)
        self.make("two/a.txt", ns=1_700_000_000_987_000_000)
        self.assertEqual(self.reason("a.txt", mtime=self.SEC), "multiple")  # 只给到秒：分不清
        self.assertEqual(self.reason("a.txt", mtime=self.MS), "found")

    def test_unique_folder(self):
        for name in ("资料 夹", "src", "my.project", "示例.app", "稿子.rtfd"):
            self.index.clear()
            d = self.folder(name)
            (d / "inside").write_bytes(b"x")
            os.utime(d, ns=(self.NS, self.NS))
            for ms in (self.MS, self.SEC):
                r = self.ui.find_dropped_file(name, "", ms, True)
                self.assertEqual((r["reason"], r["path"]), ("found", str(d.resolve())), (name, ms))

    def test_folder_size_is_ignored_and_time_is_not(self):
        self.folder("src")
        for size in ("", "0", "96", "junk"):
            self.assertEqual(self.ui.find_dropped_file("src", size, self.MS, True)["reason"], "found", size)
        self.assertEqual(self.dir_reason("src", self.MS + 5), "none")
        self.assertEqual(self.dir_reason("src", ""), "bad_request")

    def test_several_folders(self):
        self.folder("one/src")
        self.folder("two/src")
        self.assertEqual(self.dir_reason("src"), "multiple")
        self.assertEqual(self.dir_reason("src", self.SEC), "multiple")

    def test_no_folder_files_and_symlinks_do_not_count(self):
        self.assertEqual(self.dir_reason("src"), "none")
        self.make("f/src", ns=self.NS)  # 同名的普通文件
        real = self.folder("real/target", index=False)
        (self.work / "src").symlink_to(real)
        os.utime(self.work / "src", ns=(self.NS, self.NS), follow_symlinks=False)
        self.index.append(str(self.work / "src"))
        self.assertEqual(self.dir_reason("src"), "none")
        self.folder("d/a.txt")  # 反过来：文件夹不能当文件
        self.assertEqual(self.reason("a.txt", size=(self.work / "d" / "a.txt").stat().st_size, mtime=self.MS), "none")

    def test_sensitive_and_state_folders_are_not_returned(self):
        for rel in (".ssh", ".aws", ".ssh/keys", "proj/.env", "Library/Keychains"):
            self.index.clear()
            d = self.folder(rel)
            self.assertEqual(self.dir_reason(d.name), "not_allowed", rel)
        for d in (self.tmp / "state", self.tmp / "projects" / "alpha" / "state", self.tmp / "projects" / "alpha" / "state" / "sub"):
            d.mkdir(parents=True, exist_ok=True)
            os.utime(d, ns=(self.NS, self.NS))
            self.index[:] = [str(d)]
            self.ui.MULTI = True
            self.ui.projects.ROOT = self.tmp
            self.assertEqual(self.dir_reason(d.name), "not_allowed", d)

    def test_folder_search_term_takes_the_whole_name(self):
        self.assertEqual(self.ui._search_term("my.project", True), "my.project")
        self.assertEqual(self.ui._search_term("a.project", True), "a.project")
        self.assertEqual(self.ui._search_term("(1).project", True), ".project")
        self.assertEqual(self.ui._search_term("(1).project"), "")  # 当文件看时扩展名不算分
        self.assertEqual(self.ui._search_term("js", True), "")
        self.assertEqual(self.dir_reason("js"), "none")
        self.assertEqual(self.terms, [])

    def test_folder_timeout_pauses_like_files(self):
        self.folder("src")
        self.status = "timeout"
        self.assertEqual(self.dir_reason("src"), "timeout")
        self.status = "ok"
        self.assertEqual(self.dir_reason("src"), "paused")
        self.assertEqual(len(self.terms), 1)

    def test_folder_bad_name_and_not_mac(self):
        for name in ("", "..", "a/b", "a\nb"):
            self.assertEqual(self.dir_reason(name), "bad_name", repr(name))
        self.patch(self.plat, "is_mac", lambda: False)
        self.assertEqual(self.dir_reason("src"), "not_mac")
        self.assertEqual(self.terms, [])


class SpotlightCall(Base):
    """hubplat 里真正起子进程的部分。mdfind 换成自己写的假程序，绝不跑系统的。"""

    def setUp(self):
        super().setUp()
        mock.patch.stopall()
        self.plat = self.ui.hubplat
        self.log = self.tmp / "fake.log"
        self.patch(self.plat, "MDFIND", str(self.tmp / "no-such-mdfind"))

    def fake(self, attr, body):
        f = self.tmp / ("fake-" + attr.lower())
        f.write_text(f"#!{sys.executable}\nimport os, sys, time\n"
                     f"open({str(self.log)!r}, 'a').write(f'{{os.getpid()}} {{sys.argv[1:]!r}}\\n')\n{body}\n")
        f.chmod(0o755)
        self.patch(self.plat, attr, str(f))

    def test_arguments_and_results(self):
        self.fake("MDFIND", "sys.stdout.write('/x/a b.txt\\0/y\\nz\\0')")
        self.assertEqual(self.plat.spotlight_names("a b;$(id).txt", 20), ("ok", ["/x/a b.txt", "/y\nz"]))
        self.assertIn("['-0', '-name', 'a b;$(id).txt']", self.log.read_text())

    def test_failures(self):
        self.assertEqual(self.plat.spotlight_names("a", 5), ("unavailable", []))  # 程序不在
        self.fake("MDFIND", "sys.exit(1)")
        self.assertEqual(self.plat.spotlight_names("a", 20), ("unavailable", []))
        for term in ("", "-live", "a\0b"):
            self.assertEqual(self.plat.spotlight_names(term, 1), ("unavailable", []))

    def test_timeout_leaves_no_process(self):
        self.fake("MDFIND", "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)")
        started = time.monotonic()
        self.assertEqual(self.plat.spotlight_names("a", 3), ("timeout", []))
        self.assertLess(time.monotonic() - started, 30)
        pid = int(self.log.read_text().split()[0])
        with self.assertRaises(ProcessLookupError):  # 杀掉并收尸了，僵尸也不剩
            os.kill(pid, 0)


class HttpTest(Base):
    def setUp(self):
        super().setUp()
        self.ui.TOKEN = "test-token"
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (self.srv.shutdown(), self.srv.server_close(), th.join(timeout=2)))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def req(self, path, data=None, token="test-token", origin="http://127.0.0.1"):
        h = {}
        if token:
            h["X-UI-Token"] = token
        if origin and data is not None:
            h["Origin"] = origin
        r = urllib.request.Request(self.base + path, data=data, headers=h, method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, None

    def upload(self, name, data, **kw):
        return self.req("/api/upload_file?" + urllib.parse.urlencode({"name": name}), data, **kw)

    def stored(self):
        root = self.tmpdir / "attachments"
        return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []

    def test_find_needs_token_and_returns_path(self):
        f = self.make("中 文 & \"q\".txt")
        q = "/api/find_file?" + urllib.parse.urlencode({"name": f.name, "size": 5, "mtime": 1_700_000_000_123})
        self.assertEqual(self.req(q, token=None)[0], 403)
        self.assertEqual(self.req(q, token="wrong")[0], 403)
        self.assertEqual(self.terms, [])
        code, j = self.req(q)
        self.assertEqual((code, j["found"], j["path"]), (200, True, str(f.resolve())))

    def test_find_folder_needs_dir_parameter(self):
        d = self.work / "资料 夹"
        d.mkdir()
        os.utime(d, ns=(1_700_000_000_123_456_789,) * 2)
        self.index.append(str(d))
        base = {"name": d.name, "mtime": 1_700_000_000_123}
        for extra in ({"size": d.stat().st_size}, {"size": d.stat().st_size, "dir": "0"}):
            self.assertEqual(self.req("/api/find_file?" + urllib.parse.urlencode(dict(base, **extra)))[1]["reason"], "none", extra)
        j = self.req("/api/find_file?" + urllib.parse.urlencode(dict(base, dir="1")))[1]
        self.assertEqual((j["reason"], j["path"]), ("found", str(d.resolve())))

    def test_copy_keeps_extension_and_is_not_executable(self):
        for name, ext in (("报告.PDF", ".pdf"), ("a.tar.gz", ".gz"), ("Makefile", ""), ("x.中文", ""),
                          ("../../evil.txt", ".txt"), ("y.py", ".py"), ("y.pyw", ".pyw"), ("y.apk", ".apk"),
                          ("z.txt\n", ".txt"), ("empty.txt", ".txt")):
            data = b"" if name == "empty.txt" else b"plain text"
            code, j = self.upload(name, data)
            self.assertEqual(code, 200, (name, j))
            p = Path(j["path"])
            self.assertRegex(p.name, r"^\d{8}-\d{6}-[0-9a-f]{8}-f" + ext.replace(".", r"\.") + "$")
            self.assertEqual(p.parent.parent, self.tmpdir.resolve() / "attachments")
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual(p.read_bytes(), data)
            self.assertTrue(j["copy"])

    def test_copy_refuses_runnable(self):
        for name, data in (("a.command", b"echo"), ("A.APP", b"x"), ("a.sh. ", b"x"), ("a.pkg", b"x"),
                           ("a.webloc", b"x"), ("noext", b"#!/bin/sh\n"), ("a.py", b"#!/usr/bin/env python\n"),
                           ("photo.png", b"MZ\x90\x00"), ("doc.pdf", b"\x7fELF\x02"), ("a", b"\xcf\xfa\xed\xfe..."),
                           ("a", b"\xca\xfe\xba\xbe..."), ("a", b"xar!\x00"), ("a", b"FasdUAS 1.101"),
                           ("a.txt", b"book\0\0\0\0mark"), ("a.mobileconfig", b"x"), ("a.shortcut", b"x"),
                          ("a.jnlp", b"x"), ("a.prefPane", b"x"), ("a.sh\n", b"x"), ("a.sh\t", b"x"),
                          ("a.sh\u200b", b"x"), ("a.command\ufeff. \r\n", b"x"), ("a.sh\u00a0\u3000", b"x"),
                          ("a.sh\x00", b"x"), ("a.sh\u2060\ufe0f", b"x"), ("a.sh\u3164", b"x")):
            code, j = self.upload(name, data)
            self.assertEqual((code, j["reason"]), (415, "runnable"), (name, data))
        self.assertEqual(self.stored(), [])

    def test_copy_size_limit(self):
        self.patch(self.ui, "MAX_COPY_BYTES", 8)
        self.assertEqual(self.upload("a.txt", b"12345678")[0], 200)
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/api/upload_file?name=b.txt")  # 只发头：超限时后台不读正文
        for k, v in (("X-UI-Token", "test-token"), ("Origin", "http://127.0.0.1"), ("Content-Length", "9")):
            conn.putheader(k, v)
        conn.endheaders()
        r = conn.getresponse()
        code, j = r.status, json.loads(r.read())
        self.assertEqual((code, j["reason"]), (413, "too_big"))
        self.assertIn("Option+Command+C", j["error"])
        self.assertEqual(len(self.stored()), 1)

    def test_copy_needs_token_and_origin(self):
        self.assertEqual(self.upload("a.txt", b"x", token=None)[0], 403)
        self.assertEqual(self.upload("a.txt", b"x", origin=None)[0], 403)
        self.assertEqual(self.upload("a.txt", b"x", origin="http://evil.example")[0], 403)
        self.assertEqual(self.stored(), [])

    def test_image_upload_unchanged(self):
        self.assertEqual(self.ui.MAX_IMAGE_BYTES, 10 * 1024 * 1024)
        code, j = self.req("/api/upload", b"plain text")
        self.assertEqual(code, 415, j)
        code, j = self.req("/api/upload", b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        self.assertRegex(Path(j["path"]).name, r"^\d{8}-\d{6}-[0-9a-f]{8}\.png$")

    def test_copies_are_cleaned_after_seven_days(self):
        d = self.tmpdir / "attachments" / "hq"
        d.mkdir(parents=True)
        old = [d / "20200101-000000-abcdef12-f.pdf", d / "20200101-000000-abcdef12-f",
               d / "20200101-000000-abcdef12.png"]
        keep = [d / "20200101-000000-abcdef12.pdf", d / "mine-f.txt", d / "20200101-000000-1234abcd-f.txt"]
        for f in old + keep:
            f.write_bytes(b"x")
        now = 1_800_000_000
        for f in old + keep[:2]:
            os.utime(f, (now - 8 * 86400,) * 2)
        os.utime(keep[2], (now - 86400,) * 2)
        self.assertEqual(self.ui.cleanup_attachments(self.tmpdir / "attachments", now=now), 3)
        self.assertEqual(sorted(d.iterdir()), sorted(keep))


class DropBrowserTest(Base):
    """前端：真 Chrome。第一遍全是假接口，第二遍查找和复制走真的 ui.py，mdfind 仍是替身。"""

    def run_chrome(self, extra):
        chrome = util.chrome_path()
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not chrome.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(chrome), SHOT_DIR=os.environ.get("SHOT_DIR") or str(self.tmp / "shots"), **extra)
        r = subprocess.run(["node", str(util.ROOT / "tests" / "browser" / "accept_v142_drop.js")], cwd=str(util.ROOT),
                           env=env, capture_output=True, text=True, timeout=420)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_front_end_in_real_chrome(self):
        self.run_chrome({"DROP_BACKEND": ""})

    def test_real_backend_with_stub_spotlight(self):
        files = self.work / "dropfiles"  # 要在（假的）家目录下，别处的路径后台不给
        files.mkdir()
        # 索引里“有”的只是 lost/ 之外的文件和文件夹
        self.patch(self.plat, "spotlight_names", lambda term, timeout: (
            "ok", [str(f) for f in files.rglob("*") if "lost" not in f.relative_to(files).parts]))
        self.ui.TOKEN = "test-token"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.run_chrome({"DROP_BACKEND": f"http://127.0.0.1:{srv.server_address[1]}", "DROP_TOKEN": "test-token",
                         "DROP_DIR": str(files)})


if __name__ == "__main__":
    unittest.main()
