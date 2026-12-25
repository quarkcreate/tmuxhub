"""WSL2：识别 WSL；wslview / rundll32 打开网页；wslpath + explorer.exe 打开文件夹和显示文件；
普通 Linux/Mac 行为不变；install.sh 自动打开面板统一走 hub web；口令不出现在输出/报错里。"""
import contextlib
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import util

ROOT = util.ROOT


class WslBase(unittest.TestCase):
    def setUp(self):
        self.old_env = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        (self.tmp / "backup").mkdir(exist_ok=True)
        (self.tmp / "tmp").mkdir(exist_ok=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.old_path = os.environ.get("PATH", "")
        self.set_path([str(self.bin)])
        self.addCleanup(self._restore_env)
        self.osrelease = self.tmp / "osrelease"
        self.osrelease.write_text("5.15.153.1-microsoft-standard-WSL2\n")
        self.system32 = self.tmp / "system32"
        self.system32.mkdir()
        self.plat = self.load_plat()
        self.platform("linux")

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def set_path(self, dirs, keep_old=False):
        parts = list(dirs)
        if keep_old and self.old_path:
            parts.append(self.old_path)
        os.environ["PATH"] = os.pathsep.join(parts)

    def platform(self, name):
        self.addCleanup(setattr, sys, "platform", sys.platform)
        sys.platform = name

    def load_plat(self):
        p = util.load_module(ROOT / "hubplat.py", dict(os.environ))
        self.addCleanup(setattr, p, "WSL_OSRELEASE", p.WSL_OSRELEASE)
        self.addCleanup(setattr, p, "WSL_WINDOWS_DIR", p.WSL_WINDOWS_DIR)
        p.WSL_OSRELEASE = str(self.osrelease)
        p.WSL_WINDOWS_DIR = str(self.system32)
        return p

    def putbin(self, name, body, folder=None):
        folder = self.bin if folder is None else folder
        p = Path(folder) / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        return p

    def fake_logger(self, name, log_env, rc=0, folder=None, out="", err=""):
        """假的打开命令：把程序路径和每个参数写日志；可回显内容（用来确认口令不会被带出来）。"""
        lines = ["#!/bin/sh", f'printf \'%s\\n\' "$0" >> "${log_env}"',
                 f'for a in "$@"; do printf \'%s\\n\' "$a" >> "${log_env}"; done']
        if out:
            lines.append(f"printf '%s\\n' \"{out}\"")
        if err:
            lines.append(f"printf '%s\\n' \"{err}\" >&2")
        lines.append(f"exit {rc}")
        return self.putbin(name, "\n".join(lines) + "\n", folder=folder)

    def logs(self, env_name):
        p = Path(os.environ[env_name])
        return p.read_text().splitlines() if p.exists() else []

    def hub(self):
        h = util.load_hub(dict(os.environ))
        hp = h.hubplat
        self.addCleanup(setattr, hp, "_WSL_CACHE", hp._WSL_CACHE)
        self.addCleanup(setattr, hp, "WSL_OSRELEASE", hp.WSL_OSRELEASE)
        self.addCleanup(setattr, hp, "WSL_WINDOWS_DIR", hp.WSL_WINDOWS_DIR)
        hp.WSL_OSRELEASE = str(self.osrelease)
        hp.WSL_WINDOWS_DIR = str(self.system32)
        hp._WSL_CACHE = None
        return h


class IsWslTest(WslBase):
    def test_osrelease_microsoft_and_cache_reads_only_once(self):
        self.assertTrue(self.plat.is_wsl())
        # 读过一次后不再读文件，就算文件变了/读函数坏了也还记得结果
        self.osrelease.write_text("generic linux\n")
        self.plat._read_osrelease = lambda: (_ for _ in ()).throw(AssertionError("不能重复读 osrelease"))
        self.assertTrue(self.plat.is_wsl())
        # 新的模块：普通 Linux 内核字符串 -> 不是 WSL；之后再改文件也保持已记住的结果
        self.osrelease.write_text("6.8.0-generic\n")
        p2 = self.load_plat()
        self.assertFalse(p2.is_wsl())
        self.osrelease.write_text("5.15-microsoft-WSL2\n")
        self.assertFalse(p2.is_wsl())
        # 大小写也算；文件读不到当不是且不抛异常
        self.osrelease.write_text("4.4.0-Microsoft\n")
        p3 = self.load_plat()
        self.assertTrue(p3.is_wsl())
        p4 = self.load_plat()
        p4.WSL_OSRELEASE = str(self.tmp / "no-such-osrelease")
        self.assertFalse(p4.is_wsl())
        Path(p4.WSL_OSRELEASE).write_text("5.15-microsoft-WSL2\n")
        self.assertFalse(p4.is_wsl())  # 读不到也记住“不是”，不再读


class WslOpenUrlTest(WslBase):
    def test_wslview_first_success_and_url_token_never_printed(self):
        token = "fake-token-secret-272"
        url = f"http://127.0.0.1:8765/#token={token}"
        log = self.tmp / "wslview.log"
        runlog = self.tmp / "rundll.log"
        os.environ["FAKE_WSL_LOG"] = str(log)
        os.environ["FAKE_RUNDLL_LOG"] = str(runlog)
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=0, out=url, err=url)
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertTrue(self.plat.open_url(url))
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(token, out.getvalue() + err.getvalue())
        args = self.logs("FAKE_WSL_LOG")
        self.assertEqual(args[-1], url)
        self.assertFalse(runlog.exists())  # wslview 成功就不再用 rundll32

    def test_wslview_missing_or_failing_falls_back_to_rundll32(self):
        token = "tok-272"
        url = f"http://127.0.0.1:8765/#token={token}"
        wlog, rlog = self.tmp / "wsl.log", self.tmp / "run.log"
        os.environ["FAKE_WSL_LOG"] = str(wlog)
        os.environ["FAKE_RUNDLL_LOG"] = str(rlog)
        # 没有 wslview：PATH 里有 rundll32.exe
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0)
        self.assertTrue(self.plat.open_url(url))
        rargs = self.logs("FAKE_RUNDLL_LOG")
        self.assertTrue(rargs[0].endswith("/rundll32.exe"), rargs)
        self.assertEqual(rargs[1:], ["url.dll,FileProtocolHandler", url])
        # wslview 失败：也落到 rundll32
        rlog.unlink()
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=3)
        self.assertTrue(self.plat.open_url(url))
        self.assertEqual(len(self.logs("FAKE_WSL_LOG")), 2)  # 程序路径 + url
        self.assertEqual(self.logs("FAKE_RUNDLL_LOG")[1:], ["url.dll,FileProtocolHandler", url])
        # wslview 和 PATH 里的 rundll32 都失败：都返回失败、不回显口令
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=4, out=url, err=url)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertFalse(self.plat.open_url(url))
        self.assertNotIn(token, out.getvalue() + err.getvalue())

    def test_rundll32_path_priority_then_system32_fallback(self):
        url = "http://127.0.0.1:8765/#token=abc"
        log = self.tmp / "run.log"
        os.environ["FAKE_RUNDLL_LOG"] = str(log)
        # PATH 和 System32 都有：先用 PATH 的，成功了就不碰 System32
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0, folder=self.bin)
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0, folder=self.system32)
        self.assertTrue(self.plat.open_url(url))
        self.assertEqual(sum(1 for x in self.logs("FAKE_RUNDLL_LOG") if x.endswith("rundll32.exe")), 1)
        self.assertTrue(self.logs("FAKE_RUNDLL_LOG")[0].startswith(str(self.bin)), self.logs("FAKE_RUNDLL_LOG"))
        # PATH 里没有，只有 System32 有：用 System32 的
        log.unlink()
        (self.bin / "rundll32.exe").unlink()
        self.assertTrue(self.plat.open_url(url))
        self.assertTrue(self.logs("FAKE_RUNDLL_LOG")[0].startswith(str(self.system32)), self.logs("FAKE_RUNDLL_LOG"))
        # PATH 里的执行失败（非 0）：再试 System32 的
        log.unlink()
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=3, folder=self.bin)
        self.assertTrue(self.plat.open_url(url))
        lines = self.logs("FAKE_RUNDLL_LOG")
        self.assertTrue(lines[0].startswith(str(self.bin)), lines)
        self.assertTrue(any(x.startswith(str(self.system32)) for x in lines), lines)

    def test_wslview_uses_system32_fallback_before_rundll32(self):
        url = "http://127.0.0.1:8765/#token=abc"
        wlog, rlog = self.tmp / "w.log", self.tmp / "r.log"
        os.environ["FAKE_WSL_LOG"] = str(wlog)
        os.environ["FAKE_RUNDLL_LOG"] = str(rlog)
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=0, folder=self.system32)
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0, folder=self.bin)
        self.assertTrue(self.plat.open_url(url))
        self.assertTrue(self.logs("FAKE_WSL_LOG")[0].startswith(str(self.system32)))
        self.assertFalse(rlog.exists())  # wslview（System32）成功，不该再用 rundll32

    def test_no_opener_or_all_fail_returns_false_and_hub_web_hides_token(self):
        token = "never-print-this-token"
        url = f"http://127.0.0.1:8765/#token={token}"
        # PATH 和 System32 都没有任何打开命令
        empty = self.tmp / "empty"
        empty.mkdir()
        self.set_path([str(empty)])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertFalse(self.plat.open_url(url))
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        # 命令都在但都失败，还自己打印网址：外部输出不能漏到终端/报错
        wlog, rlog = self.tmp / "w.log", self.tmp / "r.log"
        os.environ["FAKE_WSL_LOG"] = str(wlog)
        os.environ["FAKE_RUNDLL_LOG"] = str(rlog)
        self.set_path([str(self.bin), str(self.system32)], keep_old=True)
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=3, out=url, err=url)
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=4, out=url, err=url)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertFalse(self.plat.open_url(url))
        self.assertNotIn(token, out.getvalue() + err.getvalue())
        # 用子进程抓 OS 级 stdout/stderr：假的打开命令自己把带口令的网址打出来，也绝不能漏出去
        code = ("import sys; sys.platform = 'linux'; sys.path.insert(0, sys.argv[1]); import hubplat; "
                "hubplat.WSL_OSRELEASE = sys.argv[2]; hubplat.WSL_WINDOWS_DIR = sys.argv[3]; "
                "hubplat._WSL_CACHE = None; "
                "ok = hubplat.open_url(sys.argv[4]); sys.exit(0 if ok is False else 1)")
        child = subprocess.run(
            [sys.executable, "-c", code, str(ROOT), str(self.osrelease), str(self.system32), url],
            env=dict(os.environ), capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn(token, child.stdout + child.stderr)
        # hub web：WSL 里也用这条路由；失败提示沿用现在的，不出现口令
        h = self.hub()
        base = h.projects.ROOT if h.MULTI else h.HOME
        base.mkdir(parents=True, exist_ok=True)
        (base / ".ui_token").write_text(token)
        os.environ["HUB_AGENT"] = "w"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            h.cmd_web([])
        msg = out.getvalue()
        self.assertIn("没能自动打开浏览器", msg)
        self.assertIn(".ui_token", msg)
        self.assertNotIn(token, msg)
        # hub web：wslview 成功时把带 token 的地址交给 wslview，但终端输出不出现口令
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0)
        (self.bin / "wslview").unlink()
        os.environ.pop("FAKE_RUNDLL_LOG", None)
        rlog_ok = self.tmp / "r_ok.log"
        os.environ["FAKE_RUNDLL_LOG"] = str(rlog_ok)
        h2 = self.hub()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            h2.cmd_web([])
        self.assertIn("已带本机 token 在浏览器打开", out.getvalue())
        self.assertNotIn(token, out.getvalue())
        passed = self.logs("FAKE_RUNDLL_LOG")
        self.assertTrue(any(f"#token={token}" in x for x in passed), passed)


class WslOpenFolderTest(WslBase):
    def setUp(self):
        super().setUp()
        self.wlog = self.tmp / "wslpath.log"
        self.elog = self.tmp / "explorer.log"
        os.environ["FAKE_WSLPATH_LOG"] = str(self.wlog)
        os.environ["FAKE_EXPLORER_LOG"] = str(self.elog)
        os.environ["FAKE_WINPATH"] = "C:\\Users\\me\\proj dir"
        self.put_wslpath()
        self.put_explorer(rc=1)

    def put_wslpath(self, rc=0, folder=None, winpath="C:\\Users\\me\\proj dir"):
        body = ("#!/bin/sh\n"
                'printf \'%s\\n\' "$0" >> "$FAKE_WSLPATH_LOG"\n'
                'for a in "$@"; do printf \'%s\\n\' "$a" >> "$FAKE_WSLPATH_LOG"; done\n'
                f"if [ \"$FAKE_WSLPATH_RC\" = 1 ]; then exit 1; fi\n"
                f"printf '%s\\n' \"{winpath}\"\n")
        return self.putbin("wslpath", body, folder=folder)

    def put_explorer(self, rc=1, folder=None, quiet=False):
        lines = ["#!/bin/sh", 'printf \'%s\\n\' "$0" >> "$FAKE_EXPLORER_LOG"',
                 'for a in "$@"; do printf \'ARG:%s\\n\' "$a" >> "$FAKE_EXPLORER_LOG"; done']
        if not quiet:
            lines.append('printf \'%s\\n\' "explorer noisy"')
        lines.append(f"exit {rc}")
        return self.putbin("explorer.exe", "\n".join(lines) + "\n", folder=folder)

    def test_open_path_and_reveal_file_use_wslpath_and_explorer_success_rc_1(self):
        # setUp 里放了会写错日志的占位 fake，这里换成正式 fake
        self.put_wslpath()
        self.put_explorer(rc=1)
        # 即使有 DISPLAY/HUB_OPEN_CMD/xdg-open，WSL 也不走 Linux 的 xdg-open
        xlog = self.tmp / "xdg.log"
        os.environ["FAKE_XDG_LOG"] = str(xlog)
        self.fake_logger("xdg-open", "FAKE_XDG_LOG", rc=0)
        os.environ["DISPLAY"] = ":0"
        os.environ["HUB_OPEN_CMD"] = str(self.bin / "xdg-open")
        folder = self.tmp / "proj dir"
        folder.mkdir()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertTrue(self.plat.open_path(folder))
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        wargs = self.logs("FAKE_WSLPATH_LOG")
        self.assertEqual(wargs[0], str(self.bin / "wslpath"))
        self.assertEqual(wargs[1:], ["-w", str(folder)])
        elog = self.logs("FAKE_EXPLORER_LOG")
        self.assertEqual(elog[0], str(self.bin / "explorer.exe"))
        self.assertEqual(elog[1:], ["ARG:C:\\Users\\me\\proj dir"])
        self.assertFalse(xlog.exists())
        # 显示文件：wslpath 转文件路径，explorer.exe /select, 选中它
        self.wlog.unlink(); self.elog.unlink()
        f = folder / "a.txt"
        f.write_text("x")
        os.environ["FAKE_WSLPATH_LOG"] = str(self.wlog)
        self.put_wslpath(winpath="C:\\Users\\me\\proj dir\\a.txt")
        self.assertTrue(self.plat.reveal_path(f))
        wargs2 = self.logs("FAKE_WSLPATH_LOG")
        self.assertEqual(wargs2[1:], ["-w", str(f)])
        elog2 = self.logs("FAKE_EXPLORER_LOG")
        self.assertEqual(elog2[1:], ["ARG:/select,", "ARG:C:\\Users\\me\\proj dir\\a.txt"])

    def test_explorer_path_priority_and_system32_fallback(self):
        self.put_wslpath()
        # PATH 和 System32 都有：先用 PATH 的，即使返回 1 也算成功，不碰 System32
        self.put_explorer(rc=1, folder=self.bin)
        self.put_explorer(rc=1, folder=self.system32)
        self.assertTrue(self.plat.open_path(self.tmp))
        elog = self.logs("FAKE_EXPLORER_LOG")
        self.assertTrue(elog[0].startswith(str(self.bin)), elog)
        self.assertFalse(any(x.startswith(str(self.system32)) for x in elog), elog)
        # PATH 里没有：用 System32 的
        self.elog.unlink()
        (self.bin / "explorer.exe").unlink()
        self.assertTrue(self.plat.open_path(self.tmp))
        self.assertTrue(self.logs("FAKE_EXPLORER_LOG")[0].startswith(str(self.system32)))
        # 真 Windows 上 explorer.exe 在 System32 的上级目录
        self.elog.unlink()
        (self.system32 / "explorer.exe").unlink()
        self.put_explorer(rc=1, folder=self.system32.parent)
        self.assertTrue(self.plat.open_path(self.tmp))
        self.assertTrue(self.logs("FAKE_EXPLORER_LOG")[0].startswith(str(self.system32.parent / "explorer.exe")))
        self.put_explorer(rc=1, folder=self.system32)
        # PATH 里的返回 2（失败）：再试 System32 的返回 1 成功
        self.elog.unlink()
        self.put_explorer(rc=2, folder=self.bin)
        self.assertTrue(self.plat.open_path(self.tmp))
        elog2 = self.logs("FAKE_EXPLORER_LOG")
        self.assertTrue(elog2[0].startswith(str(self.bin)), elog2)
        self.assertTrue(any(x.startswith(str(self.system32)) for x in elog2), elog2)

    def test_missing_or_failed_wslpath_and_explorer_return_false_without_output(self):
        self.put_wslpath()
        self.put_explorer(rc=2)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertFalse(self.plat.open_path(self.tmp))
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        # wslpath 失败：不调 explorer
        self.elog.unlink()
        os.environ["FAKE_WSLPATH_RC"] = "1"
        self.assertFalse(self.plat.open_path(self.tmp))
        self.assertFalse(self.elog.exists())
        os.environ.pop("FAKE_WSLPATH_RC", None)
        # 没有 wslpath
        (self.bin / "wslpath").unlink()
        self.assertFalse(self.plat.open_path(self.tmp))
        # wslpath 输出空：算失败
        self.put_wslpath(winpath="")
        self.assertFalse(self.plat.reveal_path(self.tmp / "a.txt"))
        self.put_wslpath()
        # 没有 explorer.exe
        (self.bin / "explorer.exe").unlink()
        self.assertFalse(self.plat.open_path(self.tmp))
        self.assertFalse(self.plat.reveal_path(self.tmp / "a.txt"))


class OrdinaryBehaviorTest(WslBase):
    def test_linux_not_wsl_keeps_xdg_open_and_no_wsl_commands(self):
        self.osrelease.write_text("6.8.0-generic\n")
        self.plat = self.load_plat()
        xlog = self.tmp / "xdg.log"
        wlog, rlog, elog = self.tmp / "w.log", self.tmp / "r.log", self.tmp / "e.log"
        os.environ["FAKE_XDG_LOG"] = str(xlog)
        os.environ["FAKE_WSL_LOG"] = str(wlog)
        os.environ["FAKE_RUNDLL_LOG"] = str(rlog)
        os.environ["FAKE_EXPLORER_LOG"] = str(elog)
        self.fake_logger("xdg-open", "FAKE_XDG_LOG", rc=0)
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=0)
        self.fake_logger("rundll32.exe", "FAKE_RUNDLL_LOG", rc=0)
        self.fake_logger("explorer.exe", "FAKE_EXPLORER_LOG", rc=0)
        os.environ["DISPLAY"] = ":0"
        os.environ.pop("HUB_OPEN_CMD", None)
        self.assertFalse(self.plat.is_wsl())
        self.assertTrue(self.plat.open_url("https://example.test/x"))
        self.assertTrue(self.plat.open_path("/tmp/dir"))
        self.assertTrue(self.plat.reveal_path("/tmp/dir/a.txt"))
        xargs = self.logs("FAKE_XDG_LOG")
        self.assertIn("https://example.test/x", xargs)
        self.assertIn("/tmp/dir", xargs)
        self.assertFalse(wlog.exists() or rlog.exists() or elog.exists())

    def test_mac_keeps_open_even_if_osrelease_looks_like_wsl(self):
        self.platform("darwin")
        olog = self.tmp / "open.log"
        wlog = self.tmp / "w.log"
        os.environ["FAKE_OPEN_LOG"] = str(olog)
        os.environ["FAKE_WSL_LOG"] = str(wlog)
        self.fake_logger("open", "FAKE_OPEN_LOG", rc=0)
        self.fake_logger("wslview", "FAKE_WSL_LOG", rc=0)
        self.assertTrue(self.plat.open_url("http://127.0.0.1:9/x"))
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[1:], ["http://127.0.0.1:9/x"])
        self.assertFalse(wlog.exists())
        self.assertTrue(self.plat.open_path("/tmp/dir"))
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[-2:], ["--", "/tmp/dir"])
        self.assertTrue(self.plat.reveal_path("/tmp/dir/a.txt"))
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[-3:], ["-R", "--", "/tmp/dir/a.txt"])


class InstallAutoOpenTest(unittest.TestCase):
    def test_install_auto_open_uses_hub_web_for_all_platforms_including_wsl(self):
        text = (ROOT / "install.sh").read_text(encoding="utf-8")
        marker = 'if [ "$REGISTER" = 1 ] && [ "$SKIP_OPEN" = 0 ]; then'
        self.assertIn(marker, text)
        block = text.split(marker, 1)[1].split("\nfi\n", 1)[0]
        self.assertIn('"$ROOT/hub" web', block)
        # 自动打开面板只走 hub web（由 hubplat 按平台/WSL 选具体命令），不在安装脚本里直接开浏览器/文件夹
        for bad in ("xdg-open", "wslview", "rundll32", "explorer.exe"):
            self.assertNotIn(bad, block)


if __name__ == "__main__":
    unittest.main()
