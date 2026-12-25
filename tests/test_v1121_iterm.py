"""项目页 iTerm 窗口未打开提示（后端判定）：
tmux list-clients 一次列全部 session、几秒缓存；有客户端/没客户端/别的项目有/命令失败/没装 iTerm/会话没起来。"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import util


class FakeTmux:
    def __init__(self, windows=None, clients="", clients_rc=0, clients_raise=False):
        self.windows = windows if windows is not None else {"hub-p1": ["w"]}
        self.clients = clients
        self.clients_rc = clients_rc
        self.clients_raise = clients_raise
        self.calls = []

    def __call__(self, *a, **kw):
        self.calls.append(a)
        cmd = a[0] if a else ""
        if cmd == "list-windows":
            if "-a" in a:
                out = "".join(f"{s}\t{w}\t{100 + i}\n" for s, ws in self.windows.items() for i, w in enumerate(ws))
                return subprocess.CompletedProcess(a, 0, out, "")
            if "-t" in a:
                sess = a[a.index("-t") + 1]
                if sess in self.windows and self.windows[sess]:
                    out = "".join(f"{w} {200 + i}\n" for i, w in enumerate(self.windows[sess]))
                    return subprocess.CompletedProcess(a, 0, out, "")
                return subprocess.CompletedProcess(a, 1, "", "no session")
        if cmd == "list-clients":
            if self.clients_raise:
                raise OSError("tmux 不可用")
            if self.clients_rc != 0:
                return subprocess.CompletedProcess(a, self.clients_rc, "", "no server running")
            return subprocess.CompletedProcess(a, 0, self.clients, "")
        if cmd in ("capture-pane", "display-message", "list-sessions"):
            return subprocess.CompletedProcess(a, 0, "", "")
        return subprocess.CompletedProcess(a, 1, "", "")

    def count(self, cmd):
        return sum(1 for a in self.calls if a and a[0] == cmd)


@unittest.skipUnless(util.IS_DARWIN, "iTerm 窗口提示仅 macOS")
class ItermHintBackendTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp(prefix="v1121iterm-", dir=str(util.TMPBASE)))
        self.root = self.tmp / "root"
        self.projects = {}
        for name, status in (("hq", "active"), ("p1", "active"), ("p2", "active")):
            d = self.root / "projects" / name
            (d / "state").mkdir(parents=True)
            (d / "inbox").mkdir(parents=True)
            (d / "agents.json").write_text(json.dumps({"boss": None, "agents": {}}))
            self.projects[name] = {"name": name, "title": name, "status": status, "dir": str(d)}
        (self.root / "projects.json").write_text(json.dumps({"projects": self.projects}, ensure_ascii=False))
        self.app = self.tmp / "iTerm.app"
        self.app.mkdir()
        self.env = {
            "AGENTHUB_ROOT": str(self.root), "HUB_PROJECT": "p1", "HUB_HOME": "",
            "HUB_TMUX_SOCKET": "v1121iterm-sock", "HUB_BACKUP_DIR": str(self.root / "backup"),
            "HUB_TMP_DIR": str(self.root / "tmp"), "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0",
            "HUB_WATCHDOG": "0", "HUB_DELIVERD_AUTO": "0", "AGENTHUB_ITERM_APP": str(self.app),
        }
        for k, v in self.env.items():
            os.environ[k] = v
        self.ui = util.load_module(util.ROOT / "ui.py", dict(self.env))
        self.ui.PROJECT = "p1"
        self.ui.HOME = self.root / "projects" / "p1"
        self.ui.SESSION = "hub-p1"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _state(self, project="p1", tmux=None):
        if tmux is not None:
            self.ui.tmux = tmux
        with self.ui.use_project(project):
            return self.ui.state()

    def test_no_client_shows_hint_and_attached_client_hides(self):
        ft = FakeTmux(windows={"hub-p1": ["w"]}, clients="")
        st = self._state("p1", ft)
        ih = st.get("iterm_hint") or {}
        self.assertTrue(ih.get("available"))
        self.assertTrue(ih.get("session"))
        self.assertIs(ih.get("attached"), False)
        self.assertTrue(ih.get("show"))
        # 普通终端 hub attach 进来的客户端也算已接入
        ft2 = FakeTmux(windows={"hub-p1": ["w"]}, clients="hub-p1\n")
        self.ui._CLIENTS_CACHE["ts"] = 0  # 清掉几秒缓存，模拟下一次重新查
        self.ui._CLIENTS_CACHE["sessions"] = None
        ih2 = self._state("p1", ft2)["iterm_hint"]
        self.assertIs(ih2.get("attached"), True)
        self.assertFalse(ih2.get("show"))

    def test_other_project_has_client_but_this_one_none(self):
        ft = FakeTmux(windows={"hub-p1": ["w"], "hub-p2": ["w"]}, clients="hub-p2\n")
        st = self._state("p1", ft)
        ih = st["iterm_hint"]
        self.assertIs(ih.get("attached"), False)
        self.assertTrue(ih.get("show"))
        # 切到有客户端的 p2：同一个缓存里的 list-clients 结果直接复用，不再起进程
        p2 = self._state("p2", ft)
        self.assertIs(p2["iterm_hint"].get("attached"), True)
        self.assertFalse(p2["iterm_hint"].get("show"))
        self.assertEqual(ft.count("list-clients"), 1)

    def test_list_clients_failure_or_exception_no_hint(self):
        ft = FakeTmux(windows={"hub-p1": ["w"]}, clients="", clients_rc=1)
        ih = self._state("p1", ft)["iterm_hint"]
        self.assertIsNone(ih.get("attached"))
        self.assertFalse(ih.get("show"))
        ft2 = FakeTmux(windows={"hub-p1": ["w"]}, clients_raise=True)
        self.ui._CLIENTS_CACHE["ts"] = 0
        self.ui._CLIENTS_CACHE["sessions"] = None
        ih2 = self._state("p1", ft2)["iterm_hint"]
        self.assertIsNone(ih2.get("attached"))
        self.assertFalse(ih2.get("show"))

    def test_no_iterm_installed_or_session_not_up_no_hint(self):
        ft = FakeTmux(windows={"hub-p1": ["w"]}, clients="")
        self.ui.ITERM_APP = str(self.tmp / "no-such-iTerm.app")
        ih = self._state("p1", ft)["iterm_hint"]
        self.assertFalse(ih.get("available"))
        self.assertFalse(ih.get("show"))
        self.assertEqual(ft.count("list-clients"), 0)
        self.ui.ITERM_APP = str(self.app)
        down = FakeTmux(windows={}, clients="")
        ih2 = self._state("p1", down)["iterm_hint"]
        self.assertFalse(ih2.get("session"))
        self.assertFalse(ih2.get("show"))
        self.assertEqual(down.count("list-clients"), 0)

    def test_list_clients_cached_for_several_seconds(self):
        ft = FakeTmux(windows={"hub-p1": ["w"]}, clients="")
        self.ui.tmux = ft
        a = self.ui.tmux_attached_sessions()
        self.assertEqual(a, set())
        ft.clients = "hub-p1\n"  # 缓存期内不改结果
        b = self.ui.tmux_attached_sessions()
        self.assertEqual(b, set())
        self.assertEqual(ft.count("list-clients"), 1)

    def test_iterm_action_reuses_attach_tabs_without_detach_flag(self):
        calls = []
        self.ui.sh = lambda *a, **k: calls.append(a) or "已在 iTerm2 中打开"
        msg = self.ui.action({"act": "iterm"})
        self.assertIn("iTerm2", msg)
        self.assertEqual(calls, [(self.ui.HUB, "attach", "--tabs")])


if __name__ == "__main__":
    unittest.main()
