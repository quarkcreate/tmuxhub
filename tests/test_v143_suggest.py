"""1.4.3 建议回复的灰字：后台用真实屏幕样本，前端在真 Chrome 里跑。"""
import json
import os
import shutil
import subprocess
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import util

RULE = "─" * 40
SAMPLE = "❯\xa0\x1b[38;5;240m现在全量测试\x1b[39m"   # Claude Code 2.1.358 的真实样本


class Base(unittest.TestCase):
    def setUp(self):
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        self.tmp, env = util.isolated_env()
        self.addCleanup(util.safe_rmtree, self.tmp)
        for k, v in env.items():
            os.environ[k] = str(v)
        os.environ.update(AGENTHUB_ROOT=str(self.tmp))
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.line, self.calls = SAMPLE, []
        p = mock.patch.object(self.ui, "tmux", self.tmux)
        p.start()
        self.addCleanup(p.stop)

    def tmux(self, *args, **kw):
        self.calls.append(args)
        return SimpleNamespace(returncode=0, stdout="\n".join(["回复内容", RULE, self.line, RULE, "  状态栏"]), stderr="")


class SuggestTest(Base):
    def test_real_samples(self):
        self.assertEqual(self.ui.suggestion("w"), "现在全量测试")
        for self.line in ("❯\xa0", "❯\xa0\x1b[39m", "❯\xa0现在全量测试"):  # 最后一个是用户自己敲的字
            self.assertEqual(self.ui.suggestion("w"), "", repr(self.line))

    def test_wrapped_suggestion_is_whole(self):
        gray, off = "\x1b[38;5;240m", "\x1b[39m"
        for self.line, want in (
                (f"❯\xa0{gray}同意发布，但先别{off}\n  {gray}推公开仓库{off}", "同意发布，但先别推公开仓库"),
                (f"❯\xa0{gray}同意发布，但先别\n  推公开仓库{off}", "同意发布，但先别推公开仓库"),  # 颜色跨行不重写
                (f"❯\xa0{gray}merge it but do not{off}   \n  {gray}push the\n  tag yet{off}", "merge it but do not push the tag yet"),
                (f"❯\xa0{gray}run tests{off}\n  {gray}--dry-run{off}", "run tests --dry-run"),
                (f"❯\xa0{gray}open /Users/u/some/long/repo/dir/nam\n{off}  {gray}e/sub/file.py now{off}",
                 "open /Users/u/some/long/repo/dir/name/sub/file.py now"),
                # 两个长词挨着、长中文后面接英文：在空格处折的，不能粘成一个词
                (f"❯\xa0{gray}/Users/u/repo/old-ver-a.md{off}\n  {gray}/Users/u/repo/new-ver-b.md{off}",
                 "/Users/u/repo/old-ver-a.md /Users/u/repo/new-ver-b.md"),
                (f"❯\xa0{gray}先看完所有改动并确认没有问题再执行main{off}\n  {gray}branch{off}",
                 "先看完所有改动并确认没有问题再执行main branch"),
                (f"❯\xa0{gray}Approve deploy\n{off}  normal text", ""),  # tmux 变回普通字时一定带重置码
                (f"❯\xa0{gray}现在全量测试{off}\n  ", "现在全量测试"),
                (f"❯\xa0{gray}同意发布{off}\n  我自己敲的", "")):
            self.assertEqual(self.ui.suggestion("w"), want, repr(self.line))

    def test_only_suggest_does_not_capture_history(self):
        self.ui.TOKEN = "test-token"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self.ui.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def get(query):
            r = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/screen?{query}",
                                       headers={"X-UI-Token": "test-token"})
            with urllib.request.urlopen(r, timeout=10) as resp:
                return json.loads(resp.read())

        self.calls.clear()
        self.assertEqual(get("name=w&only=suggest"), {"suggest": "现在全量测试"})
        captures = [c for c in self.calls if "capture-pane" in c]
        self.assertEqual(len(captures), 1, captures)
        self.assertNotIn("-S", captures[0])
        self.assertEqual(set(get("name=w")), {"text", "suggest"})


class SuggestBrowserTest(Base):
    def test_front_end_in_real_chrome(self):
        chrome = util.chrome_path()
        if not shutil.which("node"):
            self.skipTest("没有 node")
        if not chrome.exists():
            self.skipTest("没有 Google Chrome")
        env = dict(os.environ, CHROME_BIN=str(chrome), SHOT_DIR=os.environ.get("SHOT_DIR") or str(self.tmp / "shots"))
        r = subprocess.run(["node", str(util.ROOT / "tests" / "browser" / "accept_v143_suggest.js")], cwd=str(util.ROOT),
                           env=env, capture_output=True, text=True, timeout=420)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
