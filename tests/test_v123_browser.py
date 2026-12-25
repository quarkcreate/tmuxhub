"""1.2.3 指定浏览器打开面板：名单/平台命令/配置/口令与输出安全/设置页 UI。假 open 和假浏览器。"""
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import util

ROOT = util.ROOT


class BrowserBase(unittest.TestCase):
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
        os.environ["PATH"] = str(self.bin)
        os.environ.pop("HUB_OPEN_CMD", None)
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        self.addCleanup(self._restore_env)
        self.addCleanup(setattr, sys, "platform", sys.platform)
        self.osrelease = self.tmp / "osrelease"
        self.osrelease.write_text("6.8.0-generic\n")
        self.win = self.tmp / "Windows" / "System32"
        self.win.mkdir(parents=True)
        self.plat = self.load_plat()

    def _restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def platform(self, name):
        sys.platform = name

    def load_plat(self):
        p = util.load_module(ROOT / "hubplat.py", dict(os.environ))
        self.addCleanup(setattr, p, "WSL_OSRELEASE", p.WSL_OSRELEASE)
        self.addCleanup(setattr, p, "WSL_WINDOWS_DIR", p.WSL_WINDOWS_DIR)
        self.addCleanup(setattr, p, "_WSL_CACHE", p._WSL_CACHE)
        self.addCleanup(setattr, p, "MAC_APP_DIRS", p.MAC_APP_DIRS)
        p.WSL_OSRELEASE = str(self.osrelease)
        p.WSL_WINDOWS_DIR = str(self.win)
        p._WSL_CACHE = None
        return p

    def hub(self):
        h = util.load_hub(dict(os.environ))
        hp = h.hubplat
        self.addCleanup(setattr, hp, "WSL_OSRELEASE", hp.WSL_OSRELEASE)
        self.addCleanup(setattr, hp, "WSL_WINDOWS_DIR", hp.WSL_WINDOWS_DIR)
        self.addCleanup(setattr, hp, "_WSL_CACHE", hp._WSL_CACHE)
        self.addCleanup(setattr, hp, "MAC_APP_DIRS", hp.MAC_APP_DIRS)
        hp.WSL_OSRELEASE = str(self.osrelease)
        hp.WSL_WINDOWS_DIR = str(self.win)
        hp._WSL_CACHE = None
        return h

    def putbin(self, name, body, folder=None):
        folder = self.bin if folder is None else folder
        p = Path(folder) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        return p

    def logger(self, name, log_env, rc=0, out="", err="", folder=None):
        lines = ["#!/bin/sh",
                 f'if [ -n "${{{log_env}:-}}" ]; then printf "%s\\n" "$0" >> "${log_env}"; fi',
                 f'if [ -n "${{{log_env}:-}}" ]; then for a in "$@"; do printf "%s\\n" "$a" >> "${log_env}"; done; fi']
        if out:
            lines.append(f"printf '%s\\n' \"{out}\"")
        if err:
            lines.append(f"printf '%s\\n' \"{err}\" >&2")
        lines.append(f"exit {rc}")
        return self.putbin(name, "\n".join(lines) + "\n", folder=folder)

    def logs(self, env_name):
        p = Path(os.environ[env_name])
        return p.read_text().splitlines() if p.exists() else []

    def token_file(self, h, token):
        base = h.projects.ROOT if h.MULTI else h.HOME
        base.mkdir(parents=True, exist_ok=True)
        (base / ".ui_token").write_text(token)
        return base

    def run_web(self, h, args=None):
        out, err = io.StringIO(), io.StringIO()
        code = None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                h.cmd_web(list(args or []))
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 1
        return code, out.getvalue(), err.getvalue()


class BrowserListTest(BrowserBase):
    def test_fixed_name_normalization(self):
        p = self.plat
        self.assertEqual(p.SUPPORTED_BROWSERS, ("Safari", "Chrome", "Edge", "Firefox", "Opera", "Arc"))
        self.assertEqual(p.normalize_browser("Safari"), "Safari")
        self.assertEqual(p.normalize_browser("chrome"), "Chrome")
        self.assertEqual(p.normalize_browser(" EDGE "), "Edge")
        self.assertEqual(p.normalize_browser("default"), "")
        self.assertEqual(p.normalize_browser(""), "")
        self.assertIsNone(p.normalize_browser("Brave"))
        self.assertIsNone(p.normalize_browser("Google Chrome"))

    def test_changelog_browser_entry_is_under_123_only(self):
        text = (ROOT / "CHANGELOG.md").read_text()
        self.assertIn("## 1.2.3", text)
        i123 = text.index("## 1.2.3")
        i122 = text.index("## 1.2.2")
        i120 = text.index("## 1.2.0")
        self.assertLess(i123, i122)
        self.assertIn("可以指定用哪个浏览器打开面板", text[i123:i122])
        self.assertNotIn("可以指定用哪个浏览器打开面板", text[i122:i120])
        self.assertNotIn("可以指定用哪个浏览器打开面板", text[i120:])

    def test_linux_installed_browsers_from_path(self):
        self.platform("linux")
        for name in ("google-chrome", "firefox", "microsoft-edge-stable", "opera", "arc"):
            self.putbin(name, "#!/bin/sh\nexit 0\n")
        p = self.load_plat()
        self.assertEqual(p.installed_browsers(), ["Chrome", "Edge", "Firefox", "Opera"])
        self.assertTrue(p.browser_installed("Chrome"))
        self.assertFalse(p.browser_installed("Safari"))


class LinuxNoLookalikeTest(BrowserBase):
    def test_chromium_is_not_chrome_and_arc_program_is_not_the_browser(self):
        self.platform("linux")
        for name in ("chromium", "chromium-browser", "arc", "arc-browser"):
            self.putbin(name, "#!/bin/sh\nexit 0\n")
        p = self.load_plat()
        for name in ("Chrome", "Arc"):
            self.assertFalse(p.browser_installed(name), name)
            self.assertIsNone(p._linux_browser_exe(name), name)
        self.assertEqual(p.installed_browsers(), [])


class WslArcTest(BrowserBase):
    def test_arc_exe_in_path_is_not_the_browser(self):
        self.platform("linux")
        for name in ("arc.exe", "Arc.exe"):
            self.putbin(name, "#!/bin/sh\nexit 0\n")
        p = self.load_plat()
        self.assertIsNone(p._wsl_browser_exe("Arc"))


class LinuxBrowserOpenTest(BrowserBase):
    def setUp(self):
        super().setUp()
        self.platform("linux")
        self.log = self.tmp / "browser.log"
        os.environ["FAKE_BROWSER_LOG"] = str(self.log)
        self.xlog = self.tmp / "xdg.log"
        os.environ["FAKE_XDG_LOG"] = str(self.xlog)

    def test_selected_linux_browser_args_and_token_only_in_fragment(self):
        token = "tok-linux-123"
        url = f"http://127.0.0.1:8765/#token={token}"
        self.logger("google-chrome", "FAKE_BROWSER_LOG", rc=0, out=url, err=url)
        self.logger("xdg-open", "FAKE_XDG_LOG", rc=0)
        os.environ["DISPLAY"] = ":1"
        os.environ["HUB_OPEN_CMD"] = str(self.bin / "xdg-open")
        h = self.hub()
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Chrome"])
        self.assertIsNone(code, out + err)
        args = self.logs("FAKE_BROWSER_LOG")
        self.assertEqual(args[1:], [url])
        self.assertEqual(args[0], str(self.bin / "google-chrome"))
        self.assertEqual(self.logs("FAKE_XDG_LOG"), [])
        self.assertNotIn(token, out + err)
        self.assertIn("已带本机 token 在浏览器打开", out)
        # 大小写不敏感
        code2, out2, err2 = self.run_web(h, ["--browser=chrome"])
        self.assertIsNone(code2, out2 + err2)
        self.assertEqual(len(self.logs("FAKE_BROWSER_LOG")), 4)

    def test_unknown_and_missing_browser_error_lists_available_never_fallback(self):
        token = "tok-missing"
        self.logger("firefox", "FAKE_BROWSER_LOG", rc=0)
        h = self.hub()
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Brave"])
        self.assertEqual(code, 1)
        msg = out + err
        self.assertIn("不认识浏览器", msg)
        self.assertIn("Firefox", msg)
        self.assertNotIn(token, msg)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG"), [])

        code2, out2, err2 = self.run_web(h, ["--browser", "Safari"])
        self.assertEqual(code2, 1)
        msg2 = out2 + err2
        self.assertIn("没有找到浏览器「Safari」", msg2)
        self.assertIn("本机当前可用：Firefox", msg2)
        self.assertIn("不会自动改用别的浏览器", msg2)
        self.assertNotIn(token, msg2)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG"), [])

    def test_selected_linux_browser_output_is_discarded_at_os_level(self):
        token = "tok-os-discard"
        url = f"http://127.0.0.1:8765/#token={token}"
        self.logger("google-chrome", "FAKE_BROWSER_LOG", rc=0, out=url, err=url)
        code = ("import sys; sys.platform = 'linux'; sys.path.insert(0, sys.argv[1]); import hubplat; "
                "ok = hubplat.open_url(sys.argv[2], 'Chrome'); sys.exit(0 if ok else 1)")
        child = subprocess.run([sys.executable, "-c", code, str(ROOT), url],
                               env=dict(os.environ), capture_output=True, text=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        self.assertNotIn(token, child.stdout + child.stderr)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG")[1:], [url])

    def test_selected_browser_nonzero_exit_says_not_opened_no_token(self):
        token = "tok-fail"
        url = f"http://127.0.0.1:8765/#token={token}"
        self.logger("google-chrome", "FAKE_BROWSER_LOG", rc=2, out=url, err=url)
        h = self.hub()
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Chrome"])
        self.assertIsNone(code, out + err)
        self.assertIn("没能用 Chrome 打开浏览器", out)
        self.assertIn("口令在文件", out)
        self.assertNotIn(token, out + err)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG")[1:], [url])

    def test_config_browser_default_and_cli_override(self):
        token = "tok-cfg"
        os.environ["DISPLAY"] = ":1"
        self.logger("google-chrome", "FAKE_BROWSER_LOG", rc=0)
        self.logger("firefox", "FAKE_BROWSER_LOG", rc=0)
        self.logger("xdg-open", "FAKE_XDG_LOG", rc=0)
        h = self.hub()
        self.token_file(h, token)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            h.cmd_config(["set", "browser", "chrome"])
            h.cmd_config(["get", "browser"])
        self.assertEqual(h.hubconfig.load()["browser"], "Chrome")
        self.assertIn("Chrome", out.getvalue())
        code, out1, err = self.run_web(h, [])
        self.assertIsNone(code, out1 + err)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG")[0], str(self.bin / "google-chrome"))
        # --browser 只这一次优先于设置
        code, out2, err2 = self.run_web(h, ["--browser", "Firefox"])
        self.assertIsNone(code, out2 + err2)
        self.assertEqual(self.logs("FAKE_BROWSER_LOG")[2], str(self.bin / "firefox"))
        # --browser default 这一次恢复系统默认
        code, out3, err3 = self.run_web(h, ["--browser", "default"])
        self.assertIsNone(code, out3 + err3)
        self.assertEqual(len(self.logs("FAKE_XDG_LOG")), 2)
        # 配置设成 default / 清空都恢复系统默认
        with contextlib.redirect_stdout(io.StringIO()):
            h.cmd_config(["set", "browser", "default"])
        self.assertEqual(h.hubconfig.load()["browser"], "")
        with contextlib.redirect_stdout(io.StringIO()):
            h.cmd_config(["set", "browser", ""])
        self.assertEqual(h.hubconfig.load()["browser"], "")
        before = len(self.logs("FAKE_XDG_LOG"))
        code, out4, err4 = self.run_web(h, [])
        self.assertIsNone(code, out4 + err4)
        self.assertEqual(len(self.logs("FAKE_XDG_LOG")), before + 2)

    def test_config_rejects_unknown_browser_and_allows_known_uninstalled(self):
        h = self.hub()
        with self.assertRaises(SystemExit) as c:
            h.cmd_config(["set", "browser", "Brave"])
        msg = str(c.exception)
        self.assertIn("不支持的浏览器", msg)
        self.assertIn("Safari", msg)
        self.assertIn("Arc", msg)
        self.assertEqual((h.hubconfig.load().get("browser") or ""), "")
        with contextlib.redirect_stdout(io.StringIO()):
            h.cmd_config(["set", "browser", "Edge"])
        self.assertEqual(h.hubconfig.load()["browser"], "Edge")
        self.token_file(h, "tok-edge-missing")
        code, out, err = self.run_web(h, [])
        self.assertEqual(code, 1)
        self.assertIn("没有找到浏览器「Edge」", out + err)


class MacBrowserOpenTest(BrowserBase):
    def setUp(self):
        super().setUp()
        self.platform("darwin")
        self.apps = self.tmp / "Applications"
        self.apps.mkdir()
        self.log = self.tmp / "open.log"
        os.environ["FAKE_OPEN_LOG"] = str(self.log)
        self.logger("open", "FAKE_OPEN_LOG", rc=0)
        self.plat = self.load_plat()
        self.plat.MAC_APP_DIRS = (str(self.apps),)
        # 隔离 HOME 下没有 Applications，避免系统真实 app 干扰
        os.environ["HOME"] = str(self.tmp / "mac-home")
        (self.tmp / "mac-home").mkdir()

    def make_app(self, app):
        (self.apps / (app + ".app")).mkdir(parents=True, exist_ok=True)

    def test_mac_open_a_uses_app_name_and_keeps_fragment_argument(self):
        for app in ("Safari", "Google Chrome", "Microsoft Edge"):
            self.make_app(app)
        token = "tok-mac-123"
        url = f"http://127.0.0.1:8765/#token={token}"
        h = self.hub()
        h.hubplat.MAC_APP_DIRS = (str(self.apps),)
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Safari"])
        self.assertIsNone(code, out + err)
        self.assertEqual(self.logs("FAKE_OPEN_LOG"), [str(self.bin / "open"), "-a", "Safari", url])
        self.assertNotIn(token, out + err)
        self.assertIn("已带本机 token 在浏览器打开", out)
        # Chrome -> Google Chrome，Edge -> Microsoft Edge
        code, out2, err2 = self.run_web(h, ["--browser", "Chrome"])
        self.assertIsNone(code, out2 + err2)
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[-3:], ["-a", "Google Chrome", url])
        code, out3, err3 = self.run_web(h, ["--browser", "Edge"])
        self.assertIsNone(code, out3 + err3)
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[-3:], ["-a", "Microsoft Edge", url])
        # 默认仍是 open 网址（不带 -a）
        code, out4, err4 = self.run_web(h, ["--browser", "default"])
        self.assertIsNone(code, out4 + err4)
        self.assertEqual(self.logs("FAKE_OPEN_LOG")[-1:], [url])

    def test_mac_missing_and_unknown_list_available_and_no_fallback(self):
        self.make_app("Safari")
        h = self.hub()
        h.hubplat.MAC_APP_DIRS = (str(self.apps),)
        self.token_file(h, "tok-mac-missing")
        code, out, err = self.run_web(h, ["--browser", "Arc"])
        self.assertEqual(code, 1)
        self.assertIn("没有找到浏览器「Arc」", out + err)
        self.assertIn("本机当前可用：Safari", out + err)
        self.assertEqual(self.logs("FAKE_OPEN_LOG"), [])
        code2, out2, err2 = self.run_web(h, ["--browser", "Nope"])
        self.assertEqual(code2, 1)
        self.assertIn("不认识浏览器「Nope」", out2 + err2)
        self.assertIn("Safari", out2 + err2)
        self.assertEqual(self.logs("FAKE_OPEN_LOG"), [])

    def test_mac_open_nonzero_failure_has_no_token(self):
        self.make_app("Safari")
        token = "tok-mac-fail"
        url = f"http://127.0.0.1:8765/#token={token}"
        self.logger("open", "FAKE_OPEN_LOG", rc=1, out=url, err=url)
        h = self.hub()
        h.hubplat.MAC_APP_DIRS = (str(self.apps),)
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Safari"])
        self.assertIsNone(code, out + err)
        self.assertIn("没能用 Safari 打开浏览器", out)
        self.assertNotIn(token, out + err)


class WslBrowserOpenTest(BrowserBase):
    def setUp(self):
        super().setUp()
        self.platform("linux")
        self.osrelease.write_text("5.15.153.1-microsoft-standard-WSL2\n")
        self.log = self.tmp / "winbrowser.log"
        os.environ["FAKE_WIN_BROWSER_LOG"] = str(self.log)
        self.wslview_log = self.tmp / "wslview.log"
        os.environ["FAKE_WSLVIEW_LOG"] = str(self.wslview_log)
        self.plat = self.load_plat()
        self.plat._WSL_CACHE = None

    def test_wsl_uses_windows_installed_browser_path_and_never_default_fallback(self):
        # PATH 里的 Windows 浏览器
        self.logger("chrome.exe", "FAKE_WIN_BROWSER_LOG", rc=0)
        self.logger("wslview", "FAKE_WSLVIEW_LOG", rc=0)
        # 已知 Windows 安装路径（Fake Windows drive root = self.tmp）
        edge = self.tmp / "Program Files (x86)" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        edge.parent.mkdir(parents=True)
        edge.write_text("#!/bin/sh\nif [ -n \"$FAKE_WIN_BROWSER_LOG\" ]; then printf '%s\\n' \"$0\" >> \"$FAKE_WIN_BROWSER_LOG\"; for a in \"$@\"; do printf '%s\\n' \"$a\" >> \"$FAKE_WIN_BROWSER_LOG\"; done; fi\nexit 0\n")
        edge.chmod(edge.stat().st_mode | stat.S_IXUSR)
        token = "tok-wsl-123"
        url = f"http://127.0.0.1:8765/#token={token}"
        h = self.hub()
        h.hubplat._WSL_CACHE = None
        h.hubplat.WSL_OSRELEASE = str(self.osrelease)
        h.hubplat.WSL_WINDOWS_DIR = str(self.win)
        self.token_file(h, token)
        code, out, err = self.run_web(h, ["--browser", "Chrome"])
        self.assertIsNone(code, out + err)
        args = self.logs("FAKE_WIN_BROWSER_LOG")
        self.assertTrue(args[0].endswith("chrome.exe"), args)
        self.assertEqual(args[1:], [url])
        self.assertNotIn(token, out + err)
        self.assertEqual(self.logs("FAKE_WSLVIEW_LOG"), [])
        code2, out2, err2 = self.run_web(h, ["--browser", "Edge"])
        self.assertIsNone(code2, out2 + err2)
        args2 = self.logs("FAKE_WIN_BROWSER_LOG")
        self.assertEqual(args2[-2], str(edge))
        self.assertEqual(args2[-1], url)
        self.assertEqual(self.logs("FAKE_WSLVIEW_LOG"), [])

    def test_wsl_browser_still_running_after_timeout_counts_as_opened_and_is_not_killed(self):
        token = "tok-wsl-sleep"
        url = f"http://127.0.0.1:8765/#token={token}"
        pidfile = self.tmp / "chrome.pid"
        os.environ["FAKE_BROWSER_PIDFILE"] = str(pidfile)
        self.putbin("chrome.exe", (
            "#!/bin/sh\n"
            "if [ -n \"$FAKE_WIN_BROWSER_LOG\" ]; then printf '%s\\n' \"$0\" >> \"$FAKE_WIN_BROWSER_LOG\"; "
            "for a in \"$@\"; do printf '%s\\n' \"$a\" >> \"$FAKE_WIN_BROWSER_LOG\"; done; fi\n"
            "printf '%s\\n' \"$$\" > \"$FAKE_BROWSER_PIDFILE\"\n"
            "/bin/sleep 30\n"))
        h = self.hub()
        h.hubplat._WSL_CACHE = None
        h.hubplat.WSL_OSRELEASE = str(self.osrelease)
        h.hubplat.WSL_WINDOWS_DIR = str(self.win)
        h.hubplat.OPEN_WAIT = 0.4
        h.hubplat.WSL_OPEN_TIMEOUT = 0.5  # 旧写法按这个超时杀进程；新写法不看它
        self.token_file(h, token)
        t0 = time.time()
        code, out, err = self.run_web(h, ["--browser", "Chrome"])
        elapsed = time.time() - t0
        self.assertIsNone(code, out + err)
        self.assertLess(elapsed, 3, "不能在 15 秒超时后才说没打开")
        self.assertIn("已带本机 token 在浏览器打开", out)
        self.assertNotIn(token, out + err)
        self.assertTrue(pidfile.exists(), out)
        pid = int(pidfile.read_text().strip())
        def cleanup_pid():
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        self.addCleanup(cleanup_pid)
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
        self.assertTrue(alive, "浏览器进程还在跑，不能被超时杀掉")
        self.assertEqual(self.logs("FAKE_WIN_BROWSER_LOG")[1:], [url])

    def test_wsl_missing_or_unknown_browser_lists_windows_available(self):
        self.logger("chrome.exe", "FAKE_WIN_BROWSER_LOG", rc=0)
        h = self.hub()
        h.hubplat._WSL_CACHE = None
        h.hubplat.WSL_OSRELEASE = str(self.osrelease)
        h.hubplat.WSL_WINDOWS_DIR = str(self.win)
        self.token_file(h, "tok-wsl-missing")
        code, out, err = self.run_web(h, ["--browser", "Safari"])
        self.assertEqual(code, 1)
        self.assertIn("没有找到浏览器「Safari」", out + err)
        self.assertIn("本机当前可用：Chrome", out + err)
        self.assertEqual(self.logs("FAKE_WIN_BROWSER_LOG"), [])
        code2, out2, err2 = self.run_web(h, ["--browser", "Nope"])
        self.assertEqual(code2, 1)
        self.assertIn("不认识浏览器「Nope」", out2 + err2)
        self.assertIn("Chrome", out2 + err2)


class UiConfigShapeTest(BrowserBase):
    def test_ui_config_payload_includes_browser_fields(self):
        # 直接核对 /api/config 会带上的浏览器字段来源
        self.platform("linux")
        self.putbin("firefox", "#!/bin/sh\nexit 0\n")
        p = self.load_plat()
        data = {"browsers": p.installed_browsers(), "supported_browsers": list(p.SUPPORTED_BROWSERS)}
        self.assertEqual(data["browsers"], ["Firefox"])
        self.assertEqual(data["supported_browsers"], ["Safari", "Chrome", "Edge", "Firefox", "Opera", "Arc"])
        source = (ROOT / "ui.py").read_text()
        self.assertIn('"browsers": hubplat.installed_browsers()', source)


if __name__ == "__main__":
    unittest.main()
