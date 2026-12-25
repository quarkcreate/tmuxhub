"""1.0.3-C1：codex session_id 回填只认唯一证据，绝不回填用户别的对话。"""
import json
import os
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import util


class CodexSessionBackfillTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        env.update({"HUB_BACKUP_DIR": str(self.root / "backup"),
                    "HUB_TMP_DIR": str(self.root / "tmp")})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.saved_home = os.environ.get("HOME")
        self.home = self.root / "fakehome"
        (self.home / ".codex" / "sessions").mkdir(parents=True)
        os.environ["HOME"] = str(self.home)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.HOME.mkdir(parents=True, exist_ok=True)
        (self.root / "backup").mkdir()
        (self.root / "tmp").mkdir()
        self.proj = self.root / "proj"
        self.other = self.root / "other"
        self.proj.mkdir()
        self.other.mkdir()

    def tearDown(self):
        if self.saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.saved_home
        util.safe_rmtree(self.root)

    def rollout(self, sid, cwd, ts, text="普通提问", mtime=None):
        p = (self.home / ".codex" / "sessions" / "2026" / "12" / "18"
             / f"rollout-2026-12-18T00-00-00-{sid}.jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        iso = datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")
        rows = [
            {"type": "session_meta", "payload": {"id": sid, "cwd": str(cwd), "timestamp": iso}},
            # 真实 codex 的第一条用户消息是 environment_context，hub 启动说明在其后
            {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                  "content": [{"type": "text",
                                                               "text": f"<environment_context><cwd>{cwd}</cwd></environment_context>"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "user",
                                                  "content": [{"type": "text", "text": text}]}},
        ]
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
        mt = ts + 3 if mtime is None else mtime
        os.utime(p, (mt, mt))
        return p

    def test_unique_cwd_and_start_time_is_backfilled(self):
        t0 = time.time() - 100
        target = "01a287d3-46ae-7500-9719-c482fed43f01"
        other = "01a28746-bd24-7810-9230-47ccc9256c1d"
        self.rollout(target, self.proj, t0 + 2, "先读 HUB.md 然后领任务")
        # 用户自己另一个 codex 对话也在启动后写过文件，旧逻辑会先选中它
        self.rollout(other, self.other, t0 + 1, "帮我做点别的事")
        self.assertEqual(self.h.codex_ids_since(t0, str(self.proj), "worker"), [target])

    def test_multiple_same_cwd_candidates_are_not_backfilled(self):
        t0 = time.time() - 100
        self.rollout("01a287d3-0000-7000-8000-000000000001", self.proj, t0 + 2)
        self.rollout("01a287d3-0000-7000-8000-000000000002", self.proj, t0 + 3)
        self.assertEqual(self.h.codex_ids_since(t0, str(self.proj), "worker"), [])

    def test_only_user_other_chat_is_never_backfilled(self):
        t0 = time.time() - 100
        self.rollout("01a28746-bd24-7810-9230-47ccc9256c1d", self.other, t0 + 1)
        self.assertEqual(self.h.codex_ids_since(t0, str(self.proj), "worker"), [])

    def test_name_in_early_user_messages_wins(self):
        t0 = time.time() - 100
        sid = "01a287d3-46ae-7500-9719-c482fed43f01"
        self.rollout(sid, self.other, t0 + 2,
                     "你在 hub 调度台中的名字是 worker，你是执行者。")
        self.assertEqual(self.h.codex_ids_since(t0, str(self.proj), "worker"), [sid])

    def test_multiple_name_matches_are_not_backfilled(self):
        t0 = time.time() - 100
        text = "你在 hub 调度台中的名字是 worker，你是执行者。"
        self.rollout("01a287d3-0000-7000-8000-000000000001", self.proj, t0 + 2, text)
        self.rollout("01a287d3-0000-7000-8000-000000000002", self.proj, t0 + 3, text)
        self.assertEqual(self.h.codex_ids_since(t0, str(self.proj), "worker"), [])

    def test_name_prefix_does_not_match(self):
        t0 = time.time() - 100
        self.rollout("01a287d3-46ae-7500-9719-c482fed43f01", self.proj, t0 + 2,
                     "你在 hub 调度台中的名字是 worker2，你是执行者。")
        # 只按名字匹配（不传 cwd），worker2 不能被当成 worker
        self.assertEqual(self.h.codex_ids_since(t0, None, "worker"), [])

    def test_cmd_save_backfills_only_the_unique_candidate(self):
        t0 = time.time() - 100
        sid = "01a287d3-46ae-7500-9719-c482fed43f01"
        self.rollout(sid, self.proj, t0 + 2)
        self.rollout("01a28746-bd24-7810-9230-47ccc9256c1d", self.other, t0 + 1)
        r = self.h.reg()
        r["agents"]["worker"] = {"kind": "codex", "provider": "codex", "model": "gpt-6.2",
                                 "cwd": str(self.proj), "launched_at": t0}
        r["boss"] = "worker"
        self.h.save(self.h.AGENTS, r)
        self.h.cmd_save([])
        self.assertEqual(self.h.reg()["agents"]["worker"]["session_id"], sid)


if __name__ == "__main__":
    unittest.main()
