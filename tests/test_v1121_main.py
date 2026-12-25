"""1.1.21 主流程后端修复：
新建会话目录创建（--mkdir）；projects.json 读坏先备份再按磁盘重建且 install 如实提示；
设置显示版本号；文案（对话打断提示/队列状态/备份旧历史/安装脚本/bootstrap/providers）。"""
import contextlib
import io
import json
import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


def sub_env(root, home=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("HUB_", "AGENTHUB_"))}
    e.update({"TMPDIR": str(util.TMPBASE), "AGENTHUB_ROOT": str(root),
              "HUB_BACKUP_DIR": str(Path(root) / "backup"), "HUB_TMP_DIR": str(Path(root) / "tmp"),
              "HUB_NOTIFY": "0", "HUB_QUOTA_RESUME": "0", "HUB_WATCHDOG": "0",
              "HUB_DELIVERD_AUTO": "0", "HUB_LANG": "zh"})
    if home:
        e["HOME"] = str(home)
    return e


class AddMkdirTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        (self.h.HOME / "state").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_hub_add_mkdir_creates_missing_dir_and_without_refuses(self):
        work = self.tmp / "made" / "sub"
        with self.assertRaises(SystemExit) as c:
            run(self.h, "add", "w1", "claude", "--cwd", str(work))
        self.assertIn("工作目录不存在", str(c.exception))
        self.assertFalse(work.exists())
        run(self.h, "add", "w2", "claude", "--cwd", str(work), "--mkdir")
        self.assertTrue(work.is_dir())
        a = self.h.reg()["agents"]["w2"]
        self.assertEqual(Path(a["cwd"]).resolve(), work.resolve())
        # 家目录/敏感目录即使 --mkdir 也不创建
        ok, p, err = self.h.safe_cwd(str(Path.home()), mkdir=True)
        self.assertFalse(ok)
        self.assertIn("家目录", err)
        bad = self.tmp / ".ssh" / "x"
        ok, p, err = self.h.safe_cwd(str(bad), mkdir=True)
        self.assertFalse(ok)
        self.assertIn("敏感", err)
        self.assertFalse(bad.exists())

    def test_ui_action_add_passes_mkdir_and_reports_display_name_started(self):
        ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))
        ui.HOME.mkdir(parents=True, exist_ok=True)
        ap = ui.HOME / "agents.json"
        ap.write_text(json.dumps({"boss": None, "agents": {}}))
        calls = []

        def fake_sh(*args, **kw):
            calls.append(list(args))
            if len(args) > 1 and args[1] == "add":
                name = args[2]
                d = json.loads(ap.read_text())
                d["agents"][name] = {"kind": "claude", "provider": "claude", "cwd": str(self.tmp)}
                ap.write_text(json.dumps(d, ensure_ascii=False))
                return f"已登记 {name}（claude）。hub up {name} 启动"
            if len(args) > 1 and args[1] == "up":
                return f"{args[2]}: 新建会话"
            return ""

        ui.sh = fake_sh
        work = self.tmp / "fresh" / "dir"
        msg = ui.action({"act": "add", "name": "pm2", "label": "写手", "provider": "claude",
                         "cwd": str(work), "mkdir": True})
        self.assertFalse(msg.startswith("出错："), msg)
        self.assertIn("已启动", msg)
        self.assertIn("写手", msg)
        self.assertNotIn("pm2", msg)
        self.assertIn("--mkdir", calls[0])
        self.assertEqual(calls[0][calls[0].index("--cwd") + 1], str(work))


class ProjectsCorruptTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp = Path(tempfile.mkdtemp(prefix="v1121proj-", dir=str(util.TMPBASE)))
        self.root = self.tmp / "root"
        self.work = self.tmp / "work"
        self.work.mkdir(parents=True)
        self.bad = '{"projects": {"demo": {"name": "demo", "title": "演示"},, }'
        self._make_disk()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def _make_disk(self):
        demo = self.root / "projects" / "demo"
        demo.mkdir(parents=True)
        (demo / "agents.json").write_text(json.dumps({"agents": {
            "boss": {"kind": "claude", "cwd": str(self.work)}}}))
        (self.root / "projects" / "hq").mkdir(parents=True)
        (self.root / "projects" / "empty").mkdir(parents=True)
        (self.root / "projects.json").write_text(self.bad)

    def _hub(self, *args):
        return subprocess.run(["python3", str(util.ROOT / "hub"), *args],
                              cwd=str(util.ROOT), env=sub_env(self.root), capture_output=True, text=True, timeout=40)

    def test_hub_init_backs_up_and_rebuilds_from_disk_projects(self):
        r = self._hub("init")
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("项目列表文件读不了", out)
        self.assertIn("projects.json.bad-", out)
        self.assertIn("demo", out)
        self.assertIn("hq", out)
        self.assertIn("标题恢复不了", out)
        self.assertIn("工作目录已从会话记录恢复", out)
        self.assertIn(str(self.work), out)
        self.assertIn("工作目录恢复不了：empty。", out)  # 大总管没有工作目录是正常的，不提
        kept = list(self.root.glob("projects.json.bad-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), self.bad)
        self.assertEqual(stat.S_IMODE(kept[0].stat().st_mode), 0o600)
        self.assertIn(kept[0].name, out)
        reg = json.loads((self.root / "projects.json").read_text())
        self.assertEqual(set(reg["projects"]), {"demo", "hq", "empty"})
        self.assertEqual(reg["projects"]["hq"]["title"], "大总管")
        self.assertEqual(reg["projects"]["demo"]["workdir"], str(self.work))
        self.assertEqual(reg["projects"]["hq"]["workdir"], "")
        self.assertEqual(reg["projects"]["demo"]["title"], "demo")

    def test_doctor_tells_even_if_a_background_program_repaired_it(self):
        self._hub("status", "--all")  # 别的程序先读到坏文件并修好，提示用户看不到
        kept = list(self.root.glob("projects.json.bad-*"))
        self.assertEqual(len(kept), 1)
        r = self._hub("doctor")
        self.assertIn(kept[0].name, r.stdout + r.stderr)
        kept[0].rename(self.tmp / "moved.json")
        r = self._hub("doctor")
        self.assertNotIn("项目列表文件坏过", r.stdout + r.stderr)

    def test_hub_project_new_does_not_overwrite_corrupt_without_backup(self):
        r = self._hub("project", "new", "newp", "--title", "新项目", "--workdir", str(self.work))
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("项目列表文件读不了", out)
        kept = list(self.root.glob("projects.json.bad-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), self.bad)
        reg = json.loads((self.root / "projects.json").read_text())
        self.assertIn("demo", reg["projects"])
        self.assertIn("newp", reg["projects"])
        self.assertEqual(reg["projects"]["newp"]["title"], "新项目")

    def test_install_rerun_with_corrupt_projects_keeps_data_and_warns(self):
        home = self.tmp / "home"
        home.mkdir()
        e = sub_env(self.root, home=home)
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", str(self.root),
                            "--bin-dir", str(self.tmp / "bin"), "--launchd-dir", str(self.tmp / "la"),
                            "--no-register", "--skip-open"],
                           cwd=str(util.ROOT), env=e, capture_output=True, text=True, timeout=60)
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertIn("projects.json.bad-", out)
        self.assertIn("demo", out)
        self.assertIn("注意：", out)
        self.assertIn("完成", out)
        kept = list(self.root.glob("projects.json.bad-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(), self.bad)
        reg = json.loads((self.root / "projects.json").read_text())
        self.assertIn("demo", reg["projects"])
        self.assertIn("hq", reg["projects"])

    def test_install_unwritable_dir_says_plainly(self):
        blocker = self.tmp / "blocker"
        blocker.write_text("x")
        root = blocker / "sub"
        home = self.tmp / "home"
        home.mkdir()
        e = sub_env(root, home=home)
        r = subprocess.run(["sh", str(util.ROOT / "install.sh"), "--root", str(root),
                            "--bin-dir", str(self.tmp / "bin"), "--launchd-dir", str(self.tmp / "la"),
                            "--no-register", "--skip-open"],
                           cwd=str(util.ROOT), env=e, capture_output=True, text=True, timeout=60)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("安装目录不可写", out)
        self.assertNotIn("mkdir:", out)
        self.assertNotIn("Permission denied", out)


class VersionBackendTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_state_and_projects_payload_include_version(self):
        want = (util.ROOT / "VERSION").read_text().strip()
        self.assertEqual(self.ui.app_version(), want)
        self.assertEqual(self.ui.state()["version"], want)
        self.assertEqual(self.ui.projects_payload()["version"], want)


class CopyBackendTest(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        self.tmp, env = util.isolated_env()
        env.update({"HUB_BACKUP_DIR": str(self.tmp / "backup"), "HUB_TMP_DIR": str(self.tmp / "tmp")})
        for k, v in env.items():
            os.environ[k] = str(v)
        self.home = self.tmp / "home"
        (self.home / ".claude" / "projects" / "-work").mkdir(parents=True)
        self.work = self.tmp / "work"
        self.work.mkdir()
        os.environ["HOME"] = str(self.home)
        self.h = util.load_hub(env)
        self.h.tmux = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "")
        self.h.INBOX.mkdir(parents=True, exist_ok=True)
        self.h.save(self.h.AGENTS, {"boss": "boss", "agents": {
            "boss": {"kind": "claude", "cwd": str(self.work)},
            "w": {"kind": "claude", "cwd": str(self.work), "session_id": "sid-1121"}}})
        self.ui = util.load_module(util.ROOT / "ui.py", dict(os.environ))

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        util.safe_rmtree(self.tmp)

    def test_conversation_request_interrupted_is_system_not_me(self):
        p = self.home / ".claude" / "projects" / "-work" / "sid-1121.jsonl"
        p.write_text("\n".join([
            json.dumps({"type": "user", "message": {"content": "你好"}}),
            json.dumps({"type": "user", "message": {"content": "[Request interrupted by user for tool use]"}}),
            json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "在的"}]}}),
        ]) + "\n")
        conv = self.ui.conversation("w")
        self.assertTrue(conv["available"], conv)
        kinds = [m["kind"] for m in conv["messages"]]
        self.assertEqual(kinds, ["me", "system", "ai"])
        self.assertNotIn("[Request interrupted", "".join(m["text"] for m in conv["messages"] if m["kind"] == "me"))

    def test_queue_sent_pending_wording_and_key_result_not_ok(self):
        e = {"id": "q1", "from": "boss", "to": "w", "ts": "2026-12-23 10:00:00",
             "text": "hi", "status": "queued", "sent_ts": 1.0}
        (self.ui.HOME / "inbox").mkdir(parents=True, exist_ok=True)
        (self.ui.HOME / "inbox" / "w.jsonl").write_text(json.dumps(e, ensure_ascii=False) + "\n")
        jp = self.ui.queued_payload("w")
        self.assertEqual(jp["items"][0]["status_label"], "已发出，等待送达")
        self.assertNotIn("待确认", jp["items"][0]["status_label"])
        sends = []
        self.ui.tmux = lambda *a, **k: sends.append(a)
        msg = self.ui.action({"act": "key", "name": "w", "key": "esc"})
        self.assertNotEqual(msg, "ok")
        self.assertIn("Esc", msg)
        self.assertTrue(sends)

    def test_backup_old_history_message_is_plain_no_jargon(self):
        root, env = util.isolated_root()
        try:
            env = {k: v for k, v in env.items() if v is not None}
            env.update({"HUB_BACKUP_DIR": str(root / "backup"), "HUB_TMP_DIR": str(root / "tmp")})
            (root / "backup").mkdir()
            for k in ("HUB_PROJECT", "HUB_HOME", "HUB_SESSION"):
                os.environ.pop(k, None)
            for k, v in env.items():
                os.environ[k] = str(v)
            h = util.load_hub(env)
            h.ensure_hq()
            with h.use_project("hq"):
                (h.HOME / "data.txt").write_text("local")
                bare = root / "backup" / "hq.git"
                subprocess.run(["git", "-C", str(h.HOME), "-c", "user.name=x", "-c", "user.email=x@y",
                                "init", "-q"], check=True)
                subprocess.run(["git", "-C", str(h.HOME), "symbolic-ref", "HEAD", "refs/heads/master"], check=True)
                subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
                seed = root / "seed"; seed.mkdir()
                subprocess.run(["git", "-C", str(seed), "-c", "user.name=x", "-c", "user.email=x@y",
                                "init", "-q"], check=True)
                (seed / "old.txt").write_text("old")
                subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(seed), "-c", "user.name=x", "-c", "user.email=x@y",
                                "commit", "-q", "-m", "old"], check=True)
                subprocess.run(["git", "-C", str(seed), "remote", "add", "b", str(bare)], check=True)
                subprocess.run(["git", "-C", str(seed), "push", "-q", "b", "HEAD:master"], check=True)
                h._backup_if_due()
                f = h.backup_failure()
                self.assertTrue(f, f)
                self.assertIn("旧历史", f["reason"])
                self.assertIn("改名或移走", f["reason"])
                self.assertNotIn("non-fast-forward", f["reason"])
        finally:
            util.safe_rmtree(root)

    def test_static_copy_fixes(self):
        install = (util.ROOT / "install.sh").read_text()
        self.assertNotIn("测试：先把 TMPDIR", install)
        self.assertNotIn("让配置助手带你配团队", install)
        boot = (util.ROOT / "bootstrap.sh").read_text()
        self.assertNotIn("发给我", boot)
        self.assertIn("帮你安装", boot)
        prov = json.loads((util.ROOT / "providers.json").read_text())
        for p in prov.values():
            if isinstance(p, dict):
                self.assertNotIn("base_url", str(p.get("tips") or ""))
        hubtext = (util.ROOT / "hub").read_text()
        self.assertNotIn("检查网络或 base_url", hubtext)
        self.assertNotIn("base_url 不要带", hubtext)


if __name__ == "__main__":
    unittest.main()
