"""钩子：会话往别的会话窗口里打字要人确认。"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import util

# 假的窗口表：目标写法 -> (tmux 会话, 窗口名, 窗口编号)
WHERE = {"%1": ("hub-main", "x", "@1"), "x": ("hub-main", "x", "@1"), "hub-main:x": ("hub-main", "x", "@1"), "hub-main:x.0": ("hub-main", "x", "@1"),
         "@1": ("hub-main", "x", "@1"), "hub-main": ("hub-main", "x", "@1"), "gem": ("hub-main", "gem", "@2"), "hub-main:gem": ("hub-main", "gem", "@2"),
         "=hub-main:gem": ("hub-main", "gem", "@2"), "hub-main:gem.0": ("hub-main", "gem", "@2"), "%2": ("hub-main", "gem", "@2"), "@2": ("hub-main", "gem", "@2"),
         "hub-hq:opus": ("hub-hq", "opus", "@3"), "hub-hq": ("hub-hq", "opus", "@3"), "mine:1": ("mine", "zsh", "@9"), "mine": ("mine", "zsh", "@9")}


class HookWindowsTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.saved)))
        self.home = Path(tempfile.mkdtemp(prefix="hookwin-")).resolve()
        self.addCleanup(util.safe_rmtree, self.home)
        self.hub_home = self.home / "agenthub" / "projects" / "main"
        self.hub_home.mkdir(parents=True)
        (self.hub_home / "agents.json").write_text(json.dumps({"agents": {"x": {"kind": "claude", "cwd": str(self.home)}}}))
        for k in ("AGENTHUB_ROOT", "TMUXHUB_ROOT", "HUB_TMUX_SOCKET"):
            os.environ.pop(k, None)
        os.environ.update(HOME=str(self.home), HUB_PROJECT="main", TMUX_PANE="%1", TMUX="/private/tmp/tmux-501/default,1,0")
        self.h = util.load_module(util.ROOT / "hooks.py")
        self.h._tmux_where = WHERE.get  # 不碰真的 tmux

    def ask(self, cmd):
        got = self.h.guard("x", "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.home)}, str(self.hub_home))
        return bool(got) and got[0] == "ask" and "窗口里打字" in got[1]

    def test_typing_into_another_window_asks(self):
        for t in ("gem", "hub-main:gem", "=hub-main:gem", "hub-main:gem.0", "%2", "@2", "hub-hq:opus", "hub-hq", "hub-new:notyet"):
            for cmd in (f"tmux send-keys -t {t} 同意 Enter", f"tmux send -t '{t}' Enter", f"tmux send-k -lt {t} 同意", f"tmux paste-buffer -t{t}", f"tmux pasteb -p -d -b b -t {t}",
                        f"tmux pipe-pane -I -t {t} 'cat /x'", f"tmux respawn-pane -k -t {t} sh", f"tmux respawnw -k -t {t}", f"/opt/homebrew/bin/tmux send-keys -t {t} y", f"tmux -L default send-keys -t {t} y"):
                self.assertTrue(self.ask(cmd), cmd)

    def test_ways_of_wrapping_it(self):
        s = "tmux send-keys -t hub-main:gem y"
        for cmd in (f"ls; {s}", f"ls && {s} && ls", f"if true; then {s}; fi", f"sh -c '{s}'", f"echo $({s})", f"nohup {s} &", f"env -u TMUX {s}", f"TMUX= {s}",
                    f"eval \"{s}\"", "T=tmux; $T send-keys -t hub-main:gem y", "W=hub-main:gem; tmux send-keys -t $W y", "for w in x gem; do tmux send-keys -t hub-main:$w y; done",
                    "echo hub-main:gem | xargs -I{} tmux send-keys -t {} y", "echo gem | xargs tmux send-keys -t", "tmux send-keys -t $(cat f) y", "tmux ls \\; send-keys -t gem y",
                    "tmux send-keys -t x y \\; send-keys -t gem y", f"tmux run-shell '{s}'", f"tmux if-shell true 'send-keys -t gem y'", "tmux bind-key a send-keys -t gem y",
                    f"tmux display-popup -E \"{s}\"", "tmux source-file /x/a.conf", f"sh <<'E'\n{s}\nE",
                    f"python3 -c \"import os; os.system('{s}')\"", "python3 - <<'E'\nimport subprocess\nsubprocess.run(['tmux','send-keys','-t','hub-main:gem','y'])\nE",
                    "osascript -e 'tell application \"iTerm\" to tell current window to write text \"y\"'"):
            self.assertTrue(self.ask(cmd), cmd)

    def test_swapping_the_text_hub_is_about_to_paste(self):
        for cmd in ("tmux load-buffer -b hubmsg-1 /x/a", "tmux set-buffer -b hubmsg-1 y", "tmux setb y", "echo y | tmux loadb -"):
            self.assertTrue(self.ask(cmd), cmd)

    def test_taking_over_a_name(self):
        """把别人改名、自己改成它的名字，之后发的消息就写它。"""
        for cmd in ("hub rename w1 w9", "hub -p main rename x w1"):
            got = self.h.guard("x", "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.home)}, str(self.hub_home))
            self.assertEqual(got and got[0], "ask", cmd)

    def test_isolated_install_protects_its_own_tmux(self):
        os.environ["HUB_TMUX_SOCKET"] = "t9"
        self.assertTrue(self.ask("tmux -L t9 send-keys -t hub-main:gem y"))
        self.assertFalse(self.ask("tmux -L t8 send-keys -t hub-main:gem y"))

    def test_unknown_own_window_asks(self):
        os.environ.pop("TMUX_PANE")
        self.assertTrue(self.ask("tmux send-keys -t hub-main:x y"))

    def test_odd_input_never_breaks_the_hook(self):
        for cmd in ("tmux", "tmux -L", "tmux send-keys -t", "tmux 'send-keys", "tmux send-keys -Z -t hub-main:gem y", "tmux $(", "tmux \\", "osascript", "tmux " + "a;" * 3000):
            t = time.time()
            self.ask(cmd)
            self.assertLess(time.time() - t, 1, cmd[:40])


if __name__ == "__main__":
    unittest.main()
