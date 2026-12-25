"""1.1.17 安装脚本修复：bootstrap 选 tag 前 fetch、重装沿用 .ui_port、
隔离根不劫持 ~/.local/bin/hub、hub init 失败报错、必需文件清单（含 bootstrap.sh）、plist sed 转义。"""
import json
import os
import plistlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import util

INSTALL = util.ROOT / "install.sh"
BOOT = util.ROOT / "bootstrap.sh"


def _link_state(p):
    try:
        return (p.is_symlink(), os.readlink(p) if p.is_symlink() else "", p.stat().st_mtime_ns)
    except OSError:
        return None


class InstallScriptAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "root"
        self.la = self.tmp / "la"
        self.real_hub = Path.home() / ".local" / "bin" / "hub"
        self.real_before = _link_state(self.real_hub)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def _env(self):
        e = dict(os.environ)
        e["HOME"] = str(self.home)
        return e

    def _run(self, *extra, root=None, script=None):
        root = Path(root or self.root)
        e = self._env()
        e["AGENTHUB_ROOT"] = str(root)
        return subprocess.run(["sh", str(script or INSTALL), "--root", str(root),
                               "--launchd-dir", str(self.la), "--no-register", "--skip-open", *extra],
                              capture_output=True, text=True, env=e)

    def test_o2_reinstall_reuses_existing_ui_port(self):
        r = self._run("--bin-dir", str(self.tmp / "bin"))
        self.assertEqual(r.returncode, 0, r.stderr)
        port_file = self.root / ".ui_port"
        self.assertTrue(port_file.read_text().strip().isdigit())
        # 模拟升级：旧 .ui_port 已存在（旧面板可能正占着这个端口），重跑 install 不能换端口
        port_file.write_text("18777\n")
        r2 = self._run("--bin-dir", str(self.tmp / "bin"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(port_file.read_text().strip(), "18777")
        if util.IS_DARWIN:
            ui_plist = (self.la / "local.tmuxhub-ui.plist").read_text()
            self.assertIn("<key>HUB_UI_PORT</key><string>18777</string>", ui_plist)

    def test_o3_isolated_root_without_bin_dir_does_not_touch_hub_link(self):
        r = self._run()   # 隔离根、未给 --bin-dir
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.home / ".local" / "bin" / "hub").exists())
        self.assertIn("未链接 hub", r.stdout)
        self.assertEqual(_link_state(self.real_hub), self.real_before)   # 真实 ~/.local/bin/hub 未被改动
        # 显式 --bin-dir 才链接到指定目录
        b = self.tmp / "bin2"
        r2 = self._run("--bin-dir", str(b))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue((b / "hub").is_symlink())
        self.assertEqual(Path(os.path.realpath(b / "hub")), (self.root / "hub").resolve())
        self.assertEqual(_link_state(self.real_hub), self.real_before)

    def test_o3_default_root_still_links_hub(self):
        r = self._run(root=self.home / "tmuxhub")   # 正式默认根（隔离 HOME 下的 ~/tmuxhub）
        self.assertEqual(r.returncode, 0, r.stderr)
        link = self.home / ".local" / "bin" / "hub"
        self.assertTrue(link.is_symlink())
        self.assertEqual(Path(os.path.realpath(link)), (self.home / "tmuxhub" / "hub").resolve())
        self.assertEqual(_link_state(self.real_hub), self.real_before)

    def test_o4_hub_init_failure_is_reported(self):
        self.root.mkdir(parents=True)
        (self.root / "projects").write_text("not a dir")   # 让 hub init 建 projects/hq 时失败
        r = self._run("--bin-dir", str(self.tmp / "bin"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("初始化失败", r.stderr)
        self.assertNotIn("完成。下一步", r.stdout)
        self.assertFalse((self.root / ".ui_port").exists())   # 失败时不再当成功继续写端口/plist
        self.assertFalse((self.la / "local.tmuxhub-ui.plist").exists())

    def test_o5_missing_required_file_dies(self):
        src = self.tmp / "src"
        src.mkdir()
        keep = ("hub", "ui.py", "ui.html", "providers.json", "HUB.md", "VERSION",
                "CHANGELOG.md", "README.md", "run_tests.sh", "install.sh", "bootstrap.sh")
        for f in keep:
            shutil.copy2(INSTALL.parent / f, src / f)   # 故意漏掉 hubvendor.py 等
        r = self._run(root=self.tmp / "r2", script=src / "install.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("缺少必需文件", r.stderr)
        self.assertIn("hubvendor.py", r.stderr)
        self.assertFalse((self.tmp / "r2" / "hub").exists())   # 清单不全时一个文件都不复制
        self.assertNotIn("完成。下一步", r.stdout)

    def test_o6_bootstrap_is_installed(self):
        r = self._run("--bin-dir", str(self.tmp / "bin"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / "bootstrap.sh").is_file())

    @unittest.skipUnless(util.IS_DARWIN, "launchd plist 渲染仅 macOS")
    def test_o7_plist_escapes_ampersand_and_pipe(self):
        root = self.tmp / "a&b|c"
        r = self._run("--bin-dir", str(self.tmp / "bin"), root=root)
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in ("local.tmuxhub", "local.tmuxhub-ui", "local.tmuxhub-deliverd"):
            text = (self.la / (n + ".plist")).read_text()
            self.assertNotIn("__HUB_HOME__", text)
            d = plistlib.loads(text.encode("utf-8"))   # & 未转义会让 XML 解析失败
            dumped = json.dumps(d, ensure_ascii=False)
            self.assertIn(str(root).replace("&", "&amp;").replace("&amp;", "&"), dumped)
        ui = plistlib.loads((self.la / "local.tmuxhub-ui.plist").read_text().encode("utf-8"))
        self.assertEqual(ui["EnvironmentVariables"]["AGENTHUB_ROOT"], str(root))
        self.assertEqual(ui["ProgramArguments"][1], str(root) + "/ui.py")


class BootstrapFetchTest(unittest.TestCase):
    """O1：已有源码目录重跑 bootstrap.sh 时先 git fetch --tags 再挑最新 tag；fetch 失败只提示仍用本地标签。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.TMPBASE, prefix="v1117boot-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        self.tags_file = self.tmp / "tags.txt"
        self.tags_file.write_text("v1.1.0\nv1.0.3\n")
        self.app = self.tmp / "iTerm.app"
        self.app.mkdir()
        (self.tmp / "bootstrap.sh").write_text(BOOT.read_text())
        fake_install = self.tmp / "fake-install.sh"
        fake_install.write_text(
            "#!/bin/sh\n"
            "printf 'install root=%s\\n' \"$AGENTHUB_ROOT\" >> \"$HUB_TEST_LOG\"\n"
            "mkdir -p \"$AGENTHUB_ROOT\"\n"
            "printf '8765\\n' > \"$AGENTHUB_ROOT/.ui_port\"\n")
        self._exe("brew", '#!/bin/sh\nprintf "brew %s\\n" "$*" >> "$HUB_TEST_LOG"\nexit 0\n')
        self._exe("tmux", '#!/bin/sh\nexit 0\n')
        self._exe("curl", '#!/bin/sh\nprintf "%s" "200"\n')
        self._exe("zsh", '#!/bin/sh\nprintf "%s" "${HUB_TEST_LOGIN_PATH:-/usr/bin:/bin}"\n')
        self._exe("git", '''#!/bin/sh
printf "git %s\\n" "$*" >> "$HUB_TEST_LOG"
if [ "$1" = "clone" ]; then
  dest=""; for last in "$@"; do dest="$last"; done
  mkdir -p "$dest"; cp "$HUB_TEST_INSTALL" "$dest/install.sh"; mkdir -p "$dest/.git"; exit 0
fi
if [ "$1" = "-C" ]; then
  shift 2
  case "$1" in
    fetch)
      if [ "${HUB_TEST_FETCH_FAIL:-0}" = "1" ]; then echo "fatal: unable to access remote" >&2; exit 128; fi
      touch "$HUB_TEST_TAGS_FILE.fetched"; exit 0;;
    tag)
      if [ -f "$HUB_TEST_TAGS_FILE.fetched" ]; then printf 'v1.2.0\\nv1.1.0\\nv1.0.3\\n'; else printf 'v1.1.0\\nv1.0.3\\n'; fi; exit 0;;
    checkout|rev-parse) exit 0;;
  esac
  exit 0
fi
exit 0
''')

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def _exe(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def _env(self, **extra):
        e = dict(os.environ)
        e.update({
            "HOME": str(self.home), "AGENTHUB_ROOT": str(self.tmp / "tmuxhub"),
            "TMUXHUB_ITERM_APP": str(self.app),
            "TMUXHUB_REPO_URL": "https://example.invalid/tmuxhub.git",
            "TMUXHUB_RAW_URL": "https://example.invalid/bootstrap.sh",
            "HUB_TEST_LOG": str(self.log), "HUB_TEST_INSTALL": str(self.tmp / "fake-install.sh"),
            "HUB_TEST_TAGS_FILE": str(self.tags_file), "HUB_TEST_LOGIN_PATH": "/usr/bin:/bin",
            "PATH": str(self.bin) + os.pathsep + "/usr/bin:/bin", "TMPDIR": str(self.tmp),
        })
        e.pop("TMUXHUB_TAG", None)
        e.update(extra)
        return e

    def _run(self, args, env):
        return subprocess.run(["sh", str(self.tmp / "bootstrap.sh")] + args,
                              input="", text=True, encoding="utf-8", errors="replace",
                              capture_output=True, env=env, cwd=str(self.tmp))

    def _calls(self):
        return self.log.read_text() if self.log.exists() else ""

    def _existing_src(self):
        src = self.tmp / "existing-src"
        src.mkdir()
        (src / ".git").mkdir()
        (src / "install.sh").write_text((self.tmp / "fake-install.sh").read_text())
        return src

    def test_o1_existing_src_fetches_tags_before_picking_latest(self):
        src = self._existing_src()
        r = self._run(["--yes", "--no-iterm", "--src", str(src)], self._env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self._calls()
        self.assertIn("git -C " + str(src) + " fetch --tags --quiet", calls)
        self.assertLess(calls.index("fetch --tags"), calls.index("checkout -q tags/v1.2.0"))
        self.assertIn("使用版本：v1.2.0", r.stdout)        # fetch 新拉到的 tag 被选中

    def test_o1_fetch_failure_warns_and_uses_local_tags(self):
        src = self._existing_src()
        r = self._run(["--yes", "--no-iterm", "--src", str(src)], self._env(HUB_TEST_FETCH_FAIL="1"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("拉取最新版本标签失败", r.stdout + r.stderr)
        self.assertIn("使用版本：v1.1.0", r.stdout)        # 退回本地已有最新 tag
        self.assertIn("checkout -q tags/v1.1.0", self._calls())

    def test_o1_fresh_clone_skips_extra_fetch(self):
        src = self.tmp / "fresh-src"
        r = self._run(["--yes", "--no-iterm", "--src", str(src)], self._env())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("fetch --tags", self._calls())


if __name__ == "__main__":
    unittest.main()
