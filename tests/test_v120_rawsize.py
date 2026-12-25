"""1.2.0 安全收紧：codex/agy 看原始屏幕后允许前，确认框显示期间窗口大小变过、
窗格最窄不到 40 列、或说不清有没有变过，都不给允许；Claude 普通允许和 hub approve 不受影响。"""
import contextlib
import io
import json
import os
import re
import subprocess
import time
import unittest
from pathlib import Path

import util

HERE = Path(__file__).parent
HOOK = "window-resized[8766]"
HOOK_LAYOUT = "window-layout-changed[8766]"
HOOK_CMD = 'set-option -wF @hub_resizes "#{e|+|:#{?@hub_resizes,#{@hub_resizes},0},1}"'


def sample(name):
    return (HERE / f"sample_ask_{name}.txt").read_text()


class FakeTerm:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.keys = []
        self.chosen = None

    def opts(self):
        return [i for i, l in enumerate(self.lines)
                if re.match(r"\s*(?:[❯›>]\s*)?(?:\d+[.)]\s*)?(?:Yes|No|Allow|Deny|Trust|Don't trust)\b", l, re.I)]

    def capture(self):
        return "\n".join(self.lines)

    def key(self, k):
        self.keys.append(k)
        o = self.opts()
        if not o:
            return
        cur = next(n for n, i in enumerate(o) if self.lines[i].lstrip().startswith(("❯", "›", ">")))
        if k == "Enter":
            self.chosen = self.lines[o[cur]]
            return
        new = cur + (1 if k == "Down" else -1)
        if not 0 <= new < len(o):
            return
        a, b = self.lines[o[cur]], self.lines[o[new]]
        g = re.search("[❯›>]", a)
        idx = g.start()
        self.lines[o[cur]] = a[:idx] + " " + a[idx + 1:]
        if idx < len(b) and b[idx] == " ":
            self.lines[o[new]] = b[:idx] + g.group() + b[idx + 1:]
        else:
            self.lines[o[new]] = b[:idx] + g.group() + b[idx:]


class RawWidthBase(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.h = util.load_hub(dict(os.environ))
        self.ui.HOME.mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "state").mkdir(parents=True, exist_ok=True)
        (self.tmp / "tmp").mkdir(exist_ok=True)
        (self.ui.HOME / "agents.json").write_text(json.dumps({"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.tmp)},
            "cx": {"kind": "codex", "cwd": str(self.tmp)},
            "ag": {"kind": "agy", "cwd": str(self.tmp)},
            "cl": {"kind": "claude", "cwd": str(self.tmp)},
        }}))
        self.panes = {n: {"window_id": "@1", "window_width": 120, "pane_width": 120,
                          "count": 0, "hook_ok": True}
                      for n in ("boss", "cx", "ag", "cl")}
        self.visible = {n: "idle prompt\n" for n in self.panes}
        self.history = {n: "idle prompt\n" for n in self.panes}
        self.terms = {n: None for n in self.panes}
        self.history_size = 0
        self.history_limit = 10000
        self.alternate = 0
        self.keys = []
        self.calls = []
        self.set_hook_ok = True
        self.ui.screen = self._scr
        self.ui.tmux = self._fake_tmux
        self.ui.agent_exited = lambda n: False
        self.h.tmux = self._fake_tmux
        self.h._cli_exited = lambda n: False
        self._bind()

    def _bind(self):
        for mod in (self.ui, self.h):
            if mod is self.ui:
                mod.screen = self._scr
                mod.agent_exited = lambda n: False
            else:
                mod._cli_exited = lambda n: False
            mod.tmux = self._fake_tmux

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def reload_ui(self):
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.ui.screen = self._scr
        self.ui.tmux = self._fake_tmux
        self.ui.agent_exited = lambda n: False

    def reload_hub(self):
        self.h = util.load_hub(dict(os.environ))
        self.h.tmux = self._fake_tmux
        self.h._cli_exited = lambda n: False

    def _list_windows_out(self, args):
        if "-a" in args:
            rows = []
            for n, p in self.panes.items():
                cnt = p["count"] if p.get("hook_ok", True) else None
                tail = f" {cnt}" if cnt is not None else ""
                rows.append(f"101 {self.ui._session()}:{n} {p['window_id']} {p['window_width']} {p['pane_width']}{tail}")
            return "\n".join(rows) + "\n"
        rows = []
        for n, p in self.panes.items():
            cnt = p["count"] if p.get("hook_ok", True) else None
            tail = f" {cnt}" if cnt is not None else ""
            rows.append(f"{n} {p['window_id']} {p['window_width']} {p['pane_width']}{tail}")
        return "\n".join(rows) + "\n"

    def _record_key(self, args, key):
        target = ""
        for i, a in enumerate(args):
            if a == "-t" and i + 1 < len(args):
                target = str(args[i + 1])
        name = target.split(":")[-1] if ":" in target else target
        self.keys.append((name, key))
        term = self.terms.get(name)
        if term is not None:
            term.key(key)
            self.visible[name] = term.capture()
            self.history[name] = self.visible[name]

    def _fake_tmux(self, *a, **k):
        self.calls.append(a)
        if not a:
            return subprocess.CompletedProcess(a, 0, "", "")
        if a[0] == "display-message":
            return subprocess.CompletedProcess(
                a, 0, f"{self.history_size}\t{self.history_limit}\t{self.alternate}\n", "")
        if a[0] == "list-windows":
            return subprocess.CompletedProcess(a, 0, self._list_windows_out(a), "")
        if a[0] == "capture-pane":
            target = ""
            for i, x in enumerate(a):
                if x == "-t" and i + 1 < len(a):
                    target = str(a[i + 1])
            name = target.split(":")[-1]
            return subprocess.CompletedProcess(a, 0, self.visible.get(name, ""), "")
        if a[0] == "send-keys":
            key = a[-1] if a else ""
            self._record_key(a, key)
            return subprocess.CompletedProcess(a, 0, "", "")
        if a[0] == "set-hook":
            return subprocess.CompletedProcess(a, 0 if self.set_hook_ok else 1, "",
                                               "" if self.set_hook_ok else "unknown command")
        return subprocess.CompletedProcess(a, 0, "", "")

    def _scr(self, name, history=0, fresh=False):
        if history == 0 and self.terms.get(name) is not None:
            return self.terms[name].capture()
        return self.visible.get(name, "") if history == 0 else self.history.get(name, self.visible.get(name, ""))

    def idle(self, name="cx"):
        self.terms[name] = None
        self.visible[name] = "idle prompt\n"
        self.history[name] = "idle prompt\n"

    def show(self, name="cx", text=None, term=False):
        text = sample("codex") if text is None else text
        self.visible[name] = text
        self.history[name] = text
        self.terms[name] = FakeTerm(text) if term else None

    def resize(self, name="cx", **kw):
        self.panes[name].update(kw)

    def seed_baseline(self):
        for n in ("cx", "ag"):
            self.idle(n)
        self.h.raw_watch_tick()
        self.h.raw_watch_tick()  # 连着两次一样才算基线

    def state(self, name="cx"):
        p = Path(self.ui.hubstate.raw_watch_path(self.ui.HOME / "state", name))
        return json.loads(p.read_text())

    def raw(self, name="cx"):
        return self.ui.raw_ask_payload(name)

    def approve_raw(self, name="cx", sig=None):
        sig = self.raw(name)["sig"] if sig is None else sig
        self.keys.clear()
        return self.ui.action({"act": "approve_raw", "name": name, "raw_sig": sig})

    def claude_box(self, path=None):
        path = str(self.tmp) if path is None else path
        return ("─" * 60 + "\n Bash command\n\n ls " + path + "\n\n Do you want to proceed?\n"
                " ❯ 1. Yes\n   2. No\n\n esc to cancel")


class RawWidthRulesTest(RawWidthBase):
    def test_rule1_window_resize_count_change_denies_allow_and_press(self):
        self.seed_baseline()
        self.show("cx", term=True)
        self.assertTrue(self.raw("cx")["can_allow"])
        sig = self.raw("cx")["sig"]
        self.resize("cx", count=1)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("窗口大小变过", r["reason"])
        self.assertIn("终端", r["reason"])
        msg = self.approve_raw("cx", sig)
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])
        self.assertIn("窗口大小变过", msg)

    def test_rule1_split_pane_narrower_without_window_resize_denies(self):
        self.seed_baseline()
        self.show("cx", term=True)
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", window_width=120, pane_width=80, count=0)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("窗口大小变过", r["reason"])
        msg = self.approve_raw("cx", r["sig"])
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])

    def test_rule1_narrow_then_widen_back_still_denied_by_counter(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", window_width=120, pane_width=120, count=2)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("窗口大小变过", r["reason"])

    def test_rule2_min_width_observed_by_deliverd_stays_denied_after_widening(self):
        self.seed_baseline()
        self.show("cx")
        self.resize("cx", window_width=30, pane_width=30, count=1)
        self.h.raw_watch_tick()  # 投递器在框显示期间看到窗格 30 列
        self.resize("cx", window_width=120, pane_width=120, count=2)
        self.h.raw_watch_tick()
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("40 列", r["reason"])
        self.assertIn("终端", r["reason"])
        msg = self.approve_raw("cx", r["sig"])
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])

    def test_rule2_narrow_baseline_denies_even_without_resize(self):
        self.idle("cx")
        self.resize("cx", window_width=30, pane_width=30, count=0)
        self.h.raw_watch_tick()
        self.show("cx")
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("40 列", r["reason"])

    def test_rule2_panel_sees_narrow_then_wide_keeps_min_width(self):
        self.seed_baseline()
        self.show("cx")
        self.resize("cx", pane_width=30, count=0)
        r1 = self.raw("cx")
        self.assertFalse(r1["can_allow"], r1)
        self.assertIn("40 列", r1["reason"])
        self.resize("cx", pane_width=120, count=0)
        r2 = self.raw("cx")
        self.assertFalse(r2["can_allow"], r2)
        self.assertIn("40 列", r2["reason"])

    def test_rule3_no_baseline_with_box_present_is_unknown_and_denied(self):
        self.show("cx", term=True)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])
        self.assertIn("终端", r["reason"])
        st = self.state("cx")
        self.assertEqual(st["baseline"], None)
        self.assertTrue(st["unknown"])
        msg = self.approve_raw("cx", r["sig"])
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])

    def test_rule3_missing_hook_counter_denies(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", hook_ok=False)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])
        self.assertIn("钩子", r["reason"])

    def test_rule3_corrupt_state_file_is_unknown_not_allow(self):
        self.seed_baseline()
        Path(self.ui.hubstate.raw_watch_path(self.ui.HOME / "state", "cx")).write_text("{broken")
        self.show("cx")
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])

    def test_rule3_window_rebuilt_changes_window_id_denies(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", window_id="@9", count=0)
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])
        self.assertIn("窗口重建", r["reason"])

    def test_rule3_deliverd_restart_without_state_while_box_present_denies(self):
        for n in ("cx", "ag"):
            p = Path(self.ui.hubstate.raw_watch_path(self.ui.HOME / "state", n))
            if p.exists():
                p.unlink()
        self.show("cx")
        self.reload_hub()
        self.h.raw_watch_tick()  # 新投递器只看到框，不知道框前多大
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])

    def test_restarting_deliverd_or_panel_keeps_changed_denial(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", count=1)
        self.h.raw_watch_tick()
        self.reload_hub()
        self.reload_ui()
        self.h.raw_watch_tick()
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("窗口大小变过", r["reason"])

    def test_box_swapped_to_another_box_keeps_changed_until_box_disappears(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", count=1)
        self.h.raw_watch_tick()
        other = sample("codex").replace("#22", "#23")
        self.show("cx", other)
        self.h.raw_watch_tick()  # 框直接换成另一个，没观察到消失
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("窗口大小变过", r["reason"])
        self.idle("cx")
        self.h.raw_watch_tick(); self.h.raw_watch_tick()  # 框消失了，基线按当前（count=1）重新记
        self.show("cx")
        r2 = self.raw("cx")
        self.assertTrue(r2["can_allow"], r2)

    def test_rule4_recheck_before_press_denies_if_resize_after_viewing(self):
        self.seed_baseline()
        self.show("cx")
        r = self.raw("cx")
        self.assertTrue(r["can_allow"])
        self.resize("cx", count=1)
        msg = self.approve_raw("cx", r["sig"])
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(self.keys, [])
        self.assertIn("窗口大小变过", msg)

    def test_rule4_recheck_after_cursor_move_before_enter_denies_on_resize(self):
        self.seed_baseline()
        self.show("cx", term=True)
        r = self.raw("cx")
        self.assertTrue(r["can_allow"])
        self.keys.clear()
        orig = self._fake_tmux

        def tmux(*a, **k):
            if a and a[0] == "send-keys" and a[-1] == "Up":
                self.resize("cx", count=1)  # 移动光标后、按回车前窗口变了
            return orig(*a, **k)
        self.ui.tmux = tmux
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": r["sig"]})
        self.assertNotIn("已代为确认", msg)
        self.assertIn(("cx", "Up"), self.keys)
        self.assertNotIn(("cx", "Enter"), self.keys)
        self.assertIn("窗口大小变过", msg)

    def test_rule4_recheck_after_cursor_move_before_enter_denies_on_pane_width(self):
        self.seed_baseline()
        self.show("cx", term=True)
        r = self.raw("cx")
        self.assertTrue(r["can_allow"])
        self.keys.clear()
        orig = self._fake_tmux

        def tmux(*a, **k):
            if a and a[0] == "send-keys" and a[-1] == "Up":
                self.resize("cx", pane_width=80, count=0)  # 左右分屏变窄，钩子计数不变
            return orig(*a, **k)
        self.ui.tmux = tmux
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": r["sig"]})
        self.assertNotIn("已代为确认", msg)
        self.assertNotIn(("cx", "Enter"), self.keys)
        self.assertIn("窗口大小变过", msg)


class HookAndScopeTest(RawWidthBase):
    def test_tmux_defaults_installs_numbered_hook_and_only_sets_counter_on_success(self):
        self.h._tmux_defaults()
        hooks = [a for a in self.calls if a and a[0] == "set-hook"]
        self.assertEqual(hooks, [("set-hook", "-g", h, HOOK_CMD) for h in (HOOK, HOOK_LAYOUT)])
        self.assertIn(("set-option", "-gw", "@hub_resizes", "0"), self.calls)
        self.calls.clear()
        self.h._tmux_defaults()
        self.assertEqual([a for a in self.calls if a and a[0] == "set-hook"],
                         [("set-hook", "-g", h, HOOK_CMD) for h in (HOOK, HOOK_LAYOUT)])
        # 旧 tmux：钩子设不上时不设全局计数，窗口读不到计数按规则三拒绝
        self.calls.clear()
        self.set_hook_ok = False
        self.h._tmux_defaults()
        self.assertNotIn(("set-option", "-gw", "@hub_resizes", "0"), self.calls)

    def test_box_unreadable_for_a_moment_after_resize_does_not_reset_baseline(self):
        # 窗口拉宽后重画的一瞬间认不出框：不能当成“没有框”，拿拉宽后的大小重新当基线
        self.seed_baseline()
        self.show("cx"); self.resize("cx", window_width=60, pane_width=60, count=1)
        self.h.raw_watch_tick()
        self.idle("cx"); self.resize("cx", window_width=120, pane_width=120, count=2)
        self.h.raw_watch_tick()
        self.show("cx")
        r = self.raw()
        self.assertFalse(r["can_allow"], r)
        self.idle("cx"); self.h.raw_watch_tick(); self.h.raw_watch_tick()  # 真没有框、大小稳定了：恢复正常
        self.show("cx")
        self.assertTrue(self.raw()["can_allow"])

    def test_deliverd_installs_missing_hook_once(self):
        for p in self.panes.values():
            p["hook_ok"] = False
        for _ in range(3):
            self.h.raw_watch_tick()
        hooks = [c for c in self.calls if c[0] == "set-hook"]
        self.assertEqual(hooks, [("set-hook", "-g", h, HOOK_CMD) for h in (HOOK, HOOK_LAYOUT)])

    def test_same_error_is_logged_once(self):
        logs = []
        self.h.log = logs.append
        self.h._raw_watch_window_metas = lambda *_: 1 / 0
        for _ in range(3):
            self.h.raw_watch_tick()
        self.assertEqual(len(logs), 1, logs)

    def test_old_tmux_hook_failure_denies_with_unknown_reason(self):
        self.seed_baseline()
        self.show("cx")
        self.assertTrue(self.raw("cx")["can_allow"])
        self.resize("cx", hook_ok=False)
        self.set_hook_ok = False
        self.h._tmux_defaults()
        r = self.raw("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])
        self.assertIn("终端", r["reason"])

    def test_watcher_no_change_does_not_rewrite_state_file(self):
        self.seed_baseline()
        p = Path(self.ui.hubstate.raw_watch_path(self.ui.HOME / "state", "cx"))
        mtime = p.stat().st_mtime_ns
        self.h.raw_watch_tick()
        self.assertEqual(p.stat().st_mtime_ns, mtime)
        self.show("cx")
        self.h.raw_watch_tick()
        mtime2 = p.stat().st_mtime_ns
        self.h.raw_watch_tick()
        self.assertEqual(p.stat().st_mtime_ns, mtime2)

    def test_hub_approve_still_refuses_codex_and_agy_even_after_width_change(self):
        self.seed_baseline()
        for name, text in (("cx", sample("codex")), ("ag", sample("agy"))):
            self.show(name, text)
            self.resize(name, count=3, pane_width=30)
            self.h._capture = lambda n, history=0, _t=text: _t
            self.h._cli_exited = lambda n: False
            self.keys.clear()
            with self.assertRaises(SystemExit) as cm:
                self.h.CMDS["approve"]([name, "--force"])
            self.assertEqual(self.keys, [])
            self.assertIn("codex/agy", str(cm.exception))

    def test_claude_panel_allow_and_hub_approve_still_press_after_window_resize(self):
        box = self.claude_box()
        self.show("boss", box, term=True)
        # Claude 的框显示期间窗口从 120/30 变过（计数也变了），普通允许和 hub approve 都不受影响
        self.resize("boss", window_width=30, pane_width=30, count=2)
        self.h.raw_watch_tick()  # 投递器也只记 codex/agy，Claude 不被拦
        self.resize("boss", window_width=120, pane_width=120, count=3)
        self.ui._begin_request_cache()
        msg = self.ui.action({"act": "approve", "name": "boss",
                              "seen": self.ui.hubstate.dialog_text(box)})
        self.assertIn("已代为确认", msg)
        self.assertIn(("boss", "Enter"), self.keys)
        self.assertTrue(self.terms["boss"].chosen and "Yes" in self.terms["boss"].chosen)
        # hub approve 对 Claude 同样照常按下允许（真实按键，不只是原因文字）
        hterm = FakeTerm(box)
        self.terms["boss"] = hterm
        self.visible["boss"] = box
        self.history["boss"] = box
        self.h._cli_exited = lambda n: False
        self.h.tmux = self._fake_tmux
        self.keys.clear()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.h.CMDS["approve"](["boss"])
        self.assertIn("已代为确认", buf.getvalue())
        self.assertIn(("boss", "Enter"), self.keys)
        self.assertTrue(hterm.chosen and "Yes" in hterm.chosen)


class RealTmuxWidthTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.sock = os.environ["HUB_TMUX_SOCKET"]
        self.sess = os.environ["HUB_SESSION"]
        (self.tmp / "state").mkdir(parents=True)
        (self.tmp / "tmp").mkdir(exist_ok=True)
        (self.tmp / "agents.json").write_text(json.dumps({
            "boss": "boss", "agents": {"cx": {"kind": "codex", "cwd": str(self.tmp)}}}))
        self.h = util.load_hub(dict(os.environ))
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        self.started = False

    def tearDown(self):
        try:
            subprocess.run(["tmux", "-L", self.sock, "kill-server"], capture_output=True, timeout=10)
        except Exception:
            pass
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _tmux(self, *a):
        return subprocess.run(["tmux", "-L", self.sock, *a], capture_output=True, text=True, timeout=10)

    def _until(self, cond):
        for _ in range(60):
            if cond():
                return True
            time.sleep(0.05)
        return False

    def _start(self):
        """起真 tmux 和一个会话窗口；返回一个函数：调用后窗口里出现确认框。"""
        self.assertEqual(self._tmux("-f", "/dev/null", "new-session", "-d", "-s", self.sess, "-x", "120", "-y", "40",
                                    "-n", "_saver", "exec sleep 120").returncode, 0)
        self.h._tmux_defaults()
        flag = self.tmp / "show_box"
        script = self.tmp / "win.sh"
        script.write_text(f"echo idle\nwhile [ ! -f {flag} ]; do sleep 0.05; done\n"
                          f"cat {HERE / 'sample_ask_codex.txt'}\nexec sleep 120\n")
        self._tmux("new-window", "-d", "-t", f"{self.sess}:", "-n", "cx", f"sh {script}")
        self.assertTrue(self._until(lambda: "idle" in self._tmux(
            "capture-pane", "-p", "-t", f"{self.sess}:cx").stdout))
        self.h.raw_watch_tick(); self.h.raw_watch_tick()

        def show():
            flag.write_text("1")
            self.assertTrue(self._until(lambda: "Press enter" in self._tmux(
                "capture-pane", "-p", "-t", f"{self.sess}:cx").stdout))
        return show

    def _split_and_close(self, side, during=lambda: None):
        pane = self._tmux("split-window", side, "-P", "-F", "#{pane_id}", "-t", f"{self.sess}:cx", "exec sleep 60").stdout.strip()
        self.assertTrue(pane)
        during()
        self._tmux("kill-pane", "-t", pane)

    def test_real_tmux_split_narrow_then_close_is_denied(self):
        self._start()()
        self.assertTrue(self.ui.raw_ask_payload("cx")["can_allow"])
        self._split_and_close("-h")  # 左右分屏挤窄，马上关掉，中间没人看到
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"], r)

    def test_real_tmux_resize_while_box_is_covered_is_denied(self):
        self._start()()

        def during():  # 上下分屏把框挡住时改大小，投递器这时认不出框
            for w in ("30", "120"):
                self._tmux("resize-window", "-t", f"{self.sess}:cx", "-x", w)
            for _ in range(3):
                self.h.raw_watch_tick()
        self._split_and_close("-v", during)
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"], r)

    def test_real_tmux_replaced_hook_is_denied_then_reinstalled(self):
        show = self._start()
        self._tmux("set-hook", "-g", "window-resized", "display-message hi")  # 不带编号：把我们的一起换掉
        show()
        r = self.ui.raw_ask_payload("cx")
        self.assertFalse(r["can_allow"], r)
        self.assertIn("说不清", r["reason"])
        self.h.raw_watch_tick()
        hooks = self._tmux("show-hooks", "-g", "window-resized").stdout
        self.assertIn("display-message hi", hooks)  # 用户自己的留着
        self.assertIn(HOOK, hooks)
        self.assertFalse(self.ui.raw_ask_payload("cx")["can_allow"])  # 补装后，这个框仍然不给

    def test_real_tmux_shrink_30_then_120_makes_raw_allow_disappear(self):
        self.started = True
        r = self._tmux("-f", "/dev/null", "new-session", "-d", "-s", self.sess,
                       "-x", "120", "-y", "40", "-n", "_saver", "echo idle; exec sleep 120")
        self.assertEqual(r.returncode, 0, r.stderr)
        # 用户自己的编号钩子不能被覆盖
        self.assertEqual(self._tmux("set-hook", "-g", "window-resized[42]",
                                    "set-option -g @user_hook 1").returncode, 0)
        self.h._tmux_defaults()
        # 不设全局 window-size manual：Ubuntu 自带的 tmux 3.6a 设了以后一新建窗口就崩溃；resize-window 本来就只管单个窗口
        script = self.tmp / "win.sh"
        flag = self.tmp / "show_box"
        script.write_text(f"echo idle\nwhile [ ! -f {flag} ]; do sleep 0.1; done\n"
                          f"cat {HERE / 'sample_ask_codex.txt'}\nexec sleep 120\n")
        r = self._tmux("new-window", "-d", "-t", f"{self.sess}:", "-n", "cx",
                       f"sh {script}")
        self.assertEqual(r.returncode, 0, r.stderr)
        hooks = self._tmux("show-hooks", "-g", "window-resized").stdout
        self.assertIn("window-resized[42]", hooks)
        self.assertIn("window-resized[8766]", hooks)
        self.h.raw_watch_tick(); self.h.raw_watch_tick()  # 框出现前记下计数和宽度（连着两次一样才算）
        self.assertTrue(Path(self.ui.hubstate.raw_watch_path(self.ui.HOME / "state", "cx")).exists())
        flag.write_text("1")
        deadline = __import__("time").time() + 5
        while __import__("time").time() < deadline:
            cap = self._tmux("capture-pane", "-p", "-J", "-t", f"{self.sess}:cx", "-S", "-200").stdout
            if "Would you like to run" in cap:
                break
            __import__("time").sleep(0.1)
        raw = self.ui.raw_ask_payload("cx")
        self.assertTrue(raw["can_allow"], raw)
        sig = raw["sig"]
        # 缩到 30 列再拉回 120 列：计数增加；允许必须消失
        self.assertEqual(self._tmux("resize-window", "-t", f"{self.sess}:cx", "-x", "30", "-y", "40").returncode, 0)
        self.assertEqual(self._tmux("resize-window", "-t", f"{self.sess}:cx", "-x", "120", "-y", "40").returncode, 0)
        self.h._tmux_defaults()  # 重复设钩子/默认值不能把已有窗口的计数清零
        r2 = self.ui.raw_ask_payload("cx")
        self.assertFalse(r2["can_allow"], r2)
        self.assertTrue(any(x in r2["reason"] for x in ("窗口大小变过", "40 列")), r2["reason"])
        sent = []
        real_tmux = self.ui.tmux

        def wrapping(*a, **k):
            if a and a[0] == "send-keys":
                sent.append(a)
            return real_tmux(*a, **k)
        self.ui.tmux = wrapping
        msg = self.ui.action({"act": "approve_raw", "name": "cx", "raw_sig": sig})
        self.assertNotIn("已代为确认", msg)
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
