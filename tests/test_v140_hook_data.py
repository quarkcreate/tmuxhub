"""钩子：会话直接改 tmuxhub 的消息、状态和登记文件要人确认。"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import util


class HookDataTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.saved)))
        self.home = Path(tempfile.mkdtemp(prefix="hookdata-")).resolve()
        self.addCleanup(util.safe_rmtree, self.home)
        self.root = self.home / "agenthub"
        self.hub_home = self.root / "projects" / "main"
        for d in ("inbox", "state"):
            (self.hub_home / d).mkdir(parents=True)
        (self.hub_home / "inbox" / "boss.jsonl").write_text("{}\n")
        (self.root / "config.json").write_text("{}")
        self.work = self.home / "work"
        self.work.mkdir()
        (self.home / "tmuxhub").symlink_to(self.root)
        (self.hub_home / "agents.json").write_text(json.dumps({"agents": {"x": {"kind": "claude", "cwd": str(self.work)}}}))
        for k in ("AGENTHUB_ROOT", "TMUXHUB_ROOT"):
            os.environ.pop(k, None)
        os.environ.update(HOME=str(self.home), HUB_PROJECT="main")
        self.h = util.load_module(util.ROOT / "hooks.py")
        self.h.ISOLATED_TMP = str(self.home / "iso")

    def ask(self, tool="Bash", cwd=None, **inp):
        got = self.h.guard("x", "PreToolUse", {"tool_name": tool, "tool_input": inp, "cwd": str(cwd or self.work)}, str(self.hub_home))
        return bool(got) and got[0] == "ask" and "登记文件" in got[1]

    def test_every_way_of_writing_asks(self):
        for where in (self.root, self.home / "tmuxhub", "~/agenthub", "~/tmuxhub", "$HOME/agenthub"):
            for rel in ("projects/main/inbox/boss.jsonl", "projects/other/inbox/a.jsonl", "projects/main/state/x.json",
                        "projects/main/tasks.json", "projects/main/agents.json", "tasks.json", "agents.json", "config.json", "projects.json",
                        "state/user_inbox.json", "state/chief.json"):
                p = f"{where}/{rel}"
                for cmd in (f"echo x >> {p}", f'echo x > "{p}"' if "~" not in p else f"echo x>{p}", f"printf x | tee -a {p}",
                            f"sed -i '' s/a/b/ {p}", f"sed -i.bak -e s/a/b/ {p}", f"cp /x/a {p}", f"mv /x/a {p}", f"mv {p} /x/a",
                            f"rm {p}", f"rm -f -- {p}", f"cd /x && hub ls; rm {p}", f"hub ls > {p}", f"F={p}; echo x >> $F",
                            f"sh -c 'echo x >> {p}'", f"echo $(rm {p})", f"for f in {p}; do rm $f; done", f"cat a > {p} <<'E'\nx\nE"):
                    self.assertTrue(self.ask(command=cmd), cmd)
                if "$" not in p:
                    full = os.path.expanduser(p)
                    for cmd in (f"python3 -c \"open('{full}','a').write('x')\"", f"python3 - <<'E'\nfrom pathlib import Path\nPath('{full}').write_text('x')\nE",
                                f"node -e \"require('fs').appendFileSync('{full}','x')\""):
                        self.assertTrue(self.ask(command=cmd), cmd)
                    self.assertTrue(self.ask("Write", file_path=full, content="x"), full)
                    self.assertTrue(self.ask("Edit", file_path=full, old_string="a", new_string="b"), full)

    def test_relative_glob_and_parent(self):
        for cwd, cmd in ((self.root, "echo x >> projects/main/inbox/boss.jsonl"), (self.work, "cd ~/agenthub/projects/main && rm inbox/boss.jsonl"),
                         (self.hub_home, "rm inbox/*"), (self.hub_home / "inbox", "rm *"), (self.work, "rm ~/agenthub/projects/*/inbox/*.jsonl"),
                         (self.work, "rm -rf ~/agenthub"), (self.work, "mv ~/agenthub/projects/main /x"), (self.work, "cp /x/tasks.json ~/agenthub/projects/main/"),
                         (self.work, "find ~/agenthub/projects -name '*.jsonl' -delete"), (self.work, "ls ~/agenthub/projects/main/inbox/* | xargs rm"),
                         (self.work, "rm ~/agenthub/projects/main/in''box/boss.jsonl"),
                         (self.work, "python3 - <<'E'\nfrom pathlib import Path\n(Path.home()/'agenthub'/'projects'/'main'/'tasks.json').write_text('x')\nE")):
            self.assertTrue(self.ask(cwd=cwd, command=cmd), cmd)
        self.assertTrue(self.ask("Write", cwd=self.hub_home, file_path="inbox/a.jsonl"))

    def test_odd_input_never_crashes_and_stays_quick(self):
        for cmd in ("'", '"$(', "`agenthub", "<<E projects", "\\", "cd $( inbox", "((((state", "for in projects", "agenthub " + "$(" * 3000, "projects " + "a>" * 20000,
                    "x='projects'\x00", "for f in " + "~/agenthub/projects/*/state/* " * 200 + "; do cat $f; done"):
            t = time.time()
            self.ask(command=cmd)
            self.assertLess(time.time() - t, 3, cmd[:40])


if __name__ == "__main__":
    unittest.main()
