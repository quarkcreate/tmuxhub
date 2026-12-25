"""bootstrap.sh 一条命令安装：隔离 HOME，假 brew/git/curl，不联网、不真装。"""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import util

BOOT = util.ROOT / "bootstrap.sh"


@unittest.skipUnless(util.IS_DARWIN, "bootstrap 的 Homebrew/iTerm/zsh 流程仅 macOS")
class OneCmdTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=util.TMPBASE, prefix="onecmd-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "tmuxhub"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        self.install = self.tmp / "fake-install.sh"
        self.install.write_text(
            "#!/bin/sh\n"
            "printf 'install root=%s\\n' \"$AGENTHUB_ROOT\" >> \"$HUB_TEST_LOG\"\n"
            "if [ \"${TMUXHUB_BOOTSTRAP:-0}\" != \"1\" ]; then echo INSTALL-NEXT-STEP; fi\n"
            "mkdir -p \"$AGENTHUB_ROOT\"\n"
            "printf '8765\\n' > \"$AGENTHUB_ROOT/.ui_port\"\n")
        self._exe("brew", '#!/bin/sh\nprintf "brew %s\\n" "$*" >> "$HUB_TEST_LOG"\nexit 0\n')
        self._exe("tmux", '#!/bin/sh\nexit 0\n')
        self._exe("curl", '#!/bin/sh\nprintf "curl %s\\n" "$*" >> "$HUB_TEST_LOG"\nprintf "%s" "${HUB_TEST_CURL_CODE:-200}"\n')
        self._exe("zsh", '#!/bin/sh\nprintf "%s" "${HUB_TEST_LOGIN_PATH:-/usr/bin:/bin}"\n')
        self._exe("git", '''#!/bin/sh
printf "git %s\\n" "$*" >> "$HUB_TEST_LOG"
if [ "$1" = "clone" ]; then
  if [ "${HUB_TEST_CLONE_FAIL:-0}" = "1" ]; then
    echo "remote: Repository not found. Authentication failed." >&2
    exit 128
  fi
  dest="$3"
  for last in "$@"; do dest="$last"; done
  mkdir -p "$dest"
  cp "$HUB_TEST_INSTALL" "$dest/install.sh"
  exit 0
fi
if [ "$1" = "-C" ]; then
  shift 2
  if [ "$1" = "tag" ]; then
    printf '%s\\n' "${HUB_TEST_TAGS:-v1.1.0
v1.0.3}"
    exit 0
  fi
  if [ "$1" = "rev-parse" ]; then
    for last in "$@"; do target="$last"; done
    case "$target" in
      refs/tags/*)
        name=${target#refs/tags/}
        printf '%s\\n' "${HUB_TEST_TAGS:-v1.1.0
v1.0.3}" | grep -qx "$name" && exit 0 || exit 1;;
      *'^{commit}')
        base=${target%\\^\\{commit\\}}
        case "$base" in
          *[!0-9a-fA-F]*) exit 1;;
          *) exit 0;;
        esac;;
    esac
    exit 1
  fi
  exit 0
fi
exit 0
''')
        self.app = self.tmp / "iTerm.app"
        self.app.mkdir()

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    def _exe(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def _env(self, brew=True, extra=None):
        path = str(self.bin) + os.pathsep + "/usr/bin:/bin"
        if not brew:
            (self.bin / "brew").unlink()
        e = dict(os.environ)
        e.update({
            "HOME": str(self.home), "AGENTHUB_ROOT": str(self.root),
            "TMUXHUB_ITERM_APP": str(self.app),
            "TMUXHUB_REPO_URL": "https://example.invalid/tmuxhub.git",
            "TMUXHUB_RAW_URL": "https://example.invalid/bootstrap.sh",
            "HUB_TEST_LOG": str(self.log), "HUB_TEST_INSTALL": str(self.install),
            "HUB_TEST_CURL_CODE": "200", "HUB_TEST_CLONE_FAIL": "0",
            "HUB_TEST_LOGIN_PATH": "/usr/bin:/bin",
            "PATH": path, "TMPDIR": str(self.tmp),
        })
        e.pop("TMUXHUB_TAG", None)
        if extra:
            e.update(extra)
        return e

    def _run(self, args, env=None, cwd=None, inp=""):
        return subprocess.run(["sh", str(self.tmp / "bootstrap.sh")] + args,
                              input=inp, text=True, encoding="utf-8", errors="replace",
                              capture_output=True, env=env or self._env(), cwd=str(cwd or self.tmp))

    def _prepare_bootstrap(self):
        (self.tmp / "bootstrap.sh").write_text(BOOT.read_text())

    def _calls(self):
        return self.log.read_text() if self.log.exists() else ""

    def test_missing_homebrew_only_prints_official_command(self):
        self._prepare_bootstrap()
        r = self._run(["--yes"], self._env(brew=False))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Homebrew", r.stdout)
        self.assertIn("raw.githubusercontent.com/Homebrew/install", r.stdout)
        self.assertNotIn("brew install tmux", r.stdout)
        self.assertNotIn("sudo", self._calls())

    def test_required_missing_prompts_and_declines(self):
        self._prepare_bootstrap()
        (self.bin / "tmux").unlink()  # /usr/bin 里没有 tmux
        r = self._run(["--no-iterm"], inp="n\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("是否现在用 Homebrew 安装", r.stdout)
        self.assertIn("还缺必装组件", r.stdout)
        self.assertNotIn("brew install", self._calls())

    def test_yes_installs_deps_clones_tag_and_writes_iterm_profile(self):
        self._prepare_bootstrap()
        (self.bin / "tmux").unlink()
        r = self._run(["--yes"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self._calls()
        self.assertIn("brew install tmux", calls)
        self.assertIn("git clone", calls)
        self.assertIn("git -C " + str(self.home / "tmuxhub-src") + " checkout -q tags/v1.1.0", calls)
        self.assertIn("install root=" + str(self.root), calls)
        prof = self.home / "Library/Application Support/iTerm2/DynamicProfiles/tmuxhub.json"
        self.assertTrue(prof.exists())
        text = prof.read_text()
        self.assertIn("tmuxhub", text)
        self.assertIn("attach-tabs.command", text)
        script = self.root / "attach-tabs.command"
        self.assertTrue(script.exists())
        self.assertIn("attach --tabs", script.read_text())
        self.assertNotIn("sudo", calls)
        # 幂等：再跑一次，不重复安装依赖，配置内容不变
        before = prof.read_text()
        r2 = self._run(["--yes"])
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(prof.read_text(), before)
        self.assertEqual(self._calls().count("install root="), 2)

    def test_no_iterm_skips_cask_and_profile(self):
        self._prepare_bootstrap()
        r = self._run(["--yes", "--no-iterm"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("--cask iterm2", self._calls())
        self.assertFalse((self.home / "Library/Application Support/iTerm2/DynamicProfiles/tmuxhub.json").exists())

    def test_clone_failure_cleans_partial_source(self):
        self._prepare_bootstrap()
        for code in ("404", "500"):
            with self.subTest(http=code):
                src = self.tmp / ("fail-src-" + code)
                r = self._run(["--yes", "--no-iterm", "--src", str(src)],
                              self._env(extra={"HUB_TEST_CLONE_FAIL": "1",
                                               "HUB_TEST_CURL_CODE": code}))
                self.assertNotEqual(r.returncode, 0)
                out = r.stdout + r.stderr
                self.assertIn("下载失败", out)
                self.assertIn("sh bootstrap.sh", out)
                self.assertIn("HTTP " + code, out)
                self.assertFalse(src.exists())
        self.assertNotIn("sudo", self._calls())

    def test_install_failure_says_how_to_retry_and_leaves_no_clone(self):
        self._prepare_bootstrap()
        (self.bin / "tmux").unlink()
        bad = self.tmp / "bad-install.sh"
        bad.write_text("#!/bin/sh\nexit 1\n")
        r = self._run(["--yes", "--no-iterm"],
                      self._env(extra={"HUB_TEST_INSTALL": str(bad)}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("安装脚本执行失败", r.stderr + r.stdout)
        self.assertFalse((self.home / "tmuxhub-src").exists())

    def _run_install(self, extra=None):
        self._prepare_bootstrap()
        return self._run(["--yes", "--no-iterm"], self._env(extra=extra))

    def test_path_missing_appends_zprofile_once_and_preserves_content(self):
        zp = self.home / ".zprofile"
        zp.write_bytes(b"export FOO=1")  # 故意没有末尾换行
        r = self._run_install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = zp.read_bytes()
        self.assertTrue(data.startswith(b"export FOO=1\n"))
        self.assertEqual(data.count(b"# tmuxhub"), 1)
        self.assertTrue(data.endswith(b"\n"))
        self.assertIn("新开一个终端", r.stdout)
        self.assertIn("安装完成。下一步", r.stdout)
        self.assertEqual(r.stdout.count("安装完成。下一步"), 1)
        self.assertNotIn("INSTALL-NEXT-STEP", r.stdout)
        self._run_install()
        data2 = zp.read_bytes()
        self.assertEqual(data2.count(b"# tmuxhub"), 1)
        self.assertTrue(data2.startswith(b"export FOO=1\n"))

    def test_path_already_present_does_not_touch_zprofile(self):
        zp = self.home / ".zprofile"
        zp.write_text("keep me\n")
        login = "/usr/bin:" + str(self.home / ".local/bin") + ":/bin"
        r = self._run_install({"HUB_TEST_LOGIN_PATH": login})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(zp.read_text(), "keep me\n")

    def test_existing_marker_is_not_duplicated(self):
        zp = self.home / ".zprofile"
        zp.write_text('export PATH="$HOME/.local/bin:$PATH"  # tmuxhub\nkeep\n')
        r = self._run_install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(zp.read_text().count("# tmuxhub"), 1)
        self.assertIn("已有配置", r.stdout)

    def test_ref_tag_checks_out_specified_tag(self):
        self._prepare_bootstrap()
        r = self._run(["--yes", "--no-iterm", "--ref", "v1.0.3"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("使用版本：标签 v1.0.3", r.stdout)
        self.assertIn("checkout -q refs/tags/v1.0.3", self._calls())
        self.assertIn("install root=" + str(self.root), self._calls())

    def test_ref_commit_checks_out_hex_commit(self):
        self._prepare_bootstrap()
        r = self._run(["--yes", "--no-iterm", "--ref", "deadbeef"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("使用版本：提交 deadbeef", r.stdout)
        self.assertIn("checkout -q deadbeef", self._calls())

    def test_ref_invalid_tag_is_rejected_without_install(self):
        self._prepare_bootstrap()
        src = self.tmp / "ref-src"
        r = self._run(["--yes", "--no-iterm", "--ref", "v9.9.9", "--src", str(src)])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("找不到标签 v9.9.9", r.stdout + r.stderr)
        self.assertNotIn("install root=", self._calls())
        self.assertNotIn("checkout", self._calls())
        self.assertFalse(src.exists())

    def test_local_source_ignores_ref_with_warning(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        (repo / "bootstrap.sh").write_text(BOOT.read_text())
        (repo / "install.sh").write_text(self.install.read_text())
        r = subprocess.run(["sh", str(repo / "bootstrap.sh"), "--yes", "--no-iterm", "--ref", "v1.0.3"],
                           input="", text=True, encoding="utf-8", errors="replace",
                           capture_output=True, env=self._env(), cwd=str(repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--ref 会被忽略", r.stdout + r.stderr)
        self.assertNotIn("checkout", self._calls())

    def test_local_source_does_not_clone_or_checkout(self):
        repo = self.tmp / "repo2"
        repo.mkdir()
        (repo / "bootstrap.sh").write_text(BOOT.read_text())
        (repo / "install.sh").write_text(self.install.read_text())
        r = subprocess.run(["sh", str(repo / "bootstrap.sh"), "--yes", "--no-iterm"],
                           input="", text=True, capture_output=True, env=self._env(), cwd=str(repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self._calls()
        self.assertNotIn("git clone", calls)
        self.assertNotIn("checkout", calls)
        self.assertIn("install root=" + str(self.root), calls)


if __name__ == "__main__":
    unittest.main()
