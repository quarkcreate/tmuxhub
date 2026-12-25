import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import util


def run(m, *argv):
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.CMDS[argv[0]](list(argv[1:]))
    return buf.getvalue()


class BackendTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.m = util.load_hub(env)

    def tearDown(self):
        util.safe_rmtree(self.tmp)

    # ---- 环境检查 ----
    def test_check_env_structure(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        env = ui.check_env()
        self.assertIn("ok", env)
        ids = {i["id"] for i in env["items"]}
        for want in ("tmux", "claude", "python3", "git", "iterm"):
            self.assertIn(want, ids)
        for i in env["items"]:
            self.assertIn("found", i)
            self.assertIn("install", i)
        self.assertTrue(next(i for i in env["items"] if i["id"] == "iterm")["optional"])

    # ---- 团队模板 ----
    def test_teams_parse(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        teams = ui.load_teams()
        ids = {t["id"] for t in teams}
        self.assertTrue({"coding", "research", "solo", "zero-key"} <= ids)
        zero = next(t for t in teams if t["id"] == "zero-key")
        self.assertTrue(all(not (m.get("model", "") or "").startswith("sk") for m in zero["members"]))
        for t in teams:
            self.assertTrue(t["name"] and t["members"])
            for m in t["members"]:
                self.assertIn("provider", m)
                self.assertIn("name", m)
            self.assertTrue(any(m.get("boss") for m in t["members"]))

    # ---- 文件读取权限 ----
    def test_read_file_inside_home_allowed(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        f = self.tmp / "out.md"
        f.write_text("hello")
        r = ui.read_file(str(f))
        self.assertEqual(r.get("text"), "hello")

    def test_read_file_agent_cwd_and_relative(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        cwd = Path(tempfile.mkdtemp(prefix="agenthub-proj-"))
        try:
            (cwd / "sub").mkdir(parents=True)
            (cwd / "sub" / "a.txt").write_text("rel")
            (self.tmp / "agents.json").write_text(json.dumps(
                {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(cwd)}}}))
            self.assertEqual(ui.read_file(str(cwd / "sub" / "a.txt"), agent="w")["text"], "rel")
            self.assertEqual(ui.read_file("sub/a.txt", agent="w")["text"], "rel")
            # 只允许“该任务负责人”的 cwd，不再并集所有会话
            self.assertIn("error", ui.read_file(str(cwd / "sub" / "a.txt")))
        finally:
            util.safe_rmtree(cwd)

    def test_read_file_output_dir_whitelist(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        proj = Path(tempfile.mkdtemp(prefix="agenthub-proj3-"))
        out = Path(tempfile.mkdtemp(prefix="agenthub-out-"))
        try:
            (out / "a.txt").write_text("ok")
            (out / ".ssh").mkdir()
            (out / ".ssh" / "id_rsa").write_text("secret")
            (self.tmp / "agents.json").write_text(json.dumps(
                {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(proj)}}}))
            (self.tmp / "tasks.json").write_text(json.dumps({"items": [
                {"id": 1, "owner": "w", "start_cwd": str(proj), "output_dirs": [str(out)]}]}))
            self.assertIn("error", ui.read_file(str(out / "a.txt"), agent="w"))
            self.assertEqual(ui.read_file(str(out / "a.txt"), agent="w", task_id="1")["text"], "ok")
            self.assertIn("error", ui.read_file(str(out / ".ssh" / "id_rsa"), agent="w", task_id="1"))
            # 清除后拒绝，并给可复制命令
            (self.tmp / "tasks.json").write_text(json.dumps({"items": [
                {"id": 1, "owner": "w", "start_cwd": str(proj), "output_dirs": []}]}))
            err = ui.read_file(str(out / "a.txt"), agent="w", task_id="1")["error"]
            self.assertIn("cat ", err)
        finally:
            util.safe_rmtree(proj)
            util.safe_rmtree(out)

    def test_task_output_command(self):
        run(self.m, "add", "a", "claude", "--model", "x")
        run(self.m, "task", "add", "T", "--to", "a")
        out = Path(tempfile.mkdtemp(prefix="agenthub-out2-"))
        try:
            run(self.m, "task", "output", "1", str(out))
            t = self.m.load(self.m.TASKS, {})["items"][0]
            self.assertIn(str(out.resolve()), t["output_dirs"])
            with self.assertRaises(SystemExit):
                run(self.m, "task", "output", "1", "~")
            run(self.m, "task", "output", "1", "--clear")
            self.assertNotIn("output_dirs", self.m.load(self.m.TASKS, {})["items"][0])
        finally:
            util.safe_rmtree(out)

    def test_reconcile_recovers_missing_inbox(self):
        run(self.m, "add", "a", "claude", "--model", "x")
        self.m.LOG.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        (self.m.LOG / "messages.log").write_text(f"[{ts}] x -> a: hello\n")
        self.assertEqual(self.m.reconcile_current(), 1)
        self.assertEqual(len(self.m.inbox_read("a")), 1)
        self.assertEqual(self.m.reconcile_current(), 0)  # 不重复补

    def test_task_diff_requires_id(self):
        with self.assertRaises(SystemExit):
            run(self.m, "task", "diff")

    def test_read_file_sensitive_and_empty(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        cwd = Path(tempfile.mkdtemp(prefix="agenthub-proj2-"))
        try:
            (cwd / ".ssh").mkdir()
            (cwd / ".ssh" / "id_rsa").write_text("secret")
            (cwd / ".env").write_text("TOKEN=1")
            (self.tmp / "agents.json").write_text(json.dumps(
                {"boss": "w", "agents": {"w": {"kind": "claude", "cwd": str(cwd)}}}))
            self.assertIn("error", ui.read_file(str(cwd / ".ssh" / "id_rsa"), agent="w"))
            self.assertIn("error", ui.read_file(str(cwd / ".env"), agent="w"))
            self.assertIn("缺少路径参数", ui.read_file("", agent="w")["error"])
        finally:
            util.safe_rmtree(cwd)

    def test_cwd_validation(self):
        # R3：cwd 必须是存在的普通目录，且不能是根/家目录
        for bad in ("/", "~", str(self.tmp / "nope")):
            with self.assertRaises(SystemExit, msg=bad):
                run(self.m, "add", "x", "claude", "--cwd", bad)
        good = Path(tempfile.mkdtemp(prefix="agenthub-good-"))
        try:
            run(self.m, "add", "okagent", "claude", "--cwd", str(good))
            self.assertIn("okagent", self.m.reg()["agents"])
        finally:
            util.safe_rmtree(good)

    def test_read_file_rejects_cwd_root(self):
        # R3 复现：cwd=/ 的会话不能让面板读全盘
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        (self.tmp / "agents.json").write_text(json.dumps(
            {"boss": "evil", "agents": {"evil": {"kind": "claude", "cwd": "/"}}}))
        self.assertIn("error", ui.read_file("/etc/hosts", agent="evil"))
        self.assertIn("error", ui.read_file(str(Path.home() / ".ssh" / "known_hosts"), agent="evil"))

    def test_read_file_outside_denied(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        r = ui.read_file("/etc/hosts")
        self.assertIn("error", r)

    def test_read_file_directory_denied(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        self.assertIn("error", ui.read_file(str(self.tmp)))

    # ---- token ----
    def test_token_lazy_and_reused(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        p = self.tmp / ".ui_token"
        self.assertFalse(p.exists())  # 隔离：import 模块不写 token
        t = ui.token()
        self.assertTrue(p.exists())
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(t), 32)
        self.assertEqual(ui.HUB, str(util.ROOT / "hub"))  # H1：用代码目录的 hub，不依赖 HUB_HOME
        self.assertTrue(ui.token_ok(t))
        self.assertFalse(ui.token_ok("bad"))
        self.assertFalse(ui.token_ok(None))
        ui2 = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        self.assertEqual(ui2.token(), t)  # 重启复用同一 token

    # ---- 名字校验（S2）----
    def test_name_validation_hub(self):
        for bad in ("a b", "x;rm", "../x", "x/y", ".", "..", "a" * 33):
            with self.assertRaises(SystemExit, msg=bad):
                run(self.m, "add", bad, "claude")
        run(self.m, "add", "a.b-c_1", "claude")
        self.assertIn("a.b-c_1", self.m.reg()["agents"])
        with self.assertRaises(SystemExit):
            run(self.m, "rename", "a.b-c_1", "bad name")

    def test_name_validation_ui(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        self.assertTrue(ui.valid_name("ok-1.a_b"))
        for bad in ("a b", "x;y", "../x", "", "a" * 33):
            self.assertFalse(ui.valid_name(bad), bad)
        # 网页 add 在调用 hub 之前就拦掉非法名
        self.assertIn("名字", ui.action({"act": "add", "name": "x;y", "provider": "claude"}))

    # ---- 低危项 ----
    def test_cli_child_detection(self):
        import time
        p = subprocess.Popen(["sh", "-c", "sleep 30; true"])  # 末尾命令让 sh 不 exec，保留子进程
        time.sleep(0.2)
        try:
            self.assertFalse(self.m._has_cli_child(p.pid))  # 普通子进程不算 CLI
        finally:
            p.kill()
        d = tempfile.mkdtemp()
        f = os.path.join(d, "claude")
        open(f, "w").write("#!/bin/sh\nsleep 30\n")
        os.chmod(f, 0o755)
        p2 = subprocess.Popen(["sh", "-c", f"'{f}' 30; true"])
        try:
            ok = False
            for _ in range(30):  # 轮询最多 3 秒，避免负载高时子进程还没起来
                if self.m._has_cli_child(p2.pid):
                    ok = True
                    break
                time.sleep(0.1)
            self.assertTrue(ok)  # 子进程是 claude 才算
        finally:
            p2.kill()
            util.safe_rmtree(d)

    def test_ollama_base_from_providers(self):
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        self.assertEqual(ui.ollama_base(), "http://localhost:11434")

    def test_code_dir(self):
        # R5：ui/hub 都从代码目录定位
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        self.assertEqual(ui.CODEDIR, util.ROOT)
        self.assertEqual(self.m.CODEDIR, util.ROOT)

    def test_unknown_agent_actions(self):
        # L4：send/approve/deny/key 先查登记表
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        for d in ({"act": "send", "name": "nope", "text": "x"},
                  {"act": "approve", "name": "nope"},
                  {"act": "deny", "name": "nope"},
                  {"act": "key", "name": "nope", "key": "enter"}):
            self.assertIn("没有会话", ui.action(d))

    def test_task_diff_invalid_id(self):
        # L2：非法任务 id 返回 error 而不是空串
        ui = util.load_module(util.ROOT / "ui.py", {"HUB_HOME": str(self.tmp)})
        d = ui.task_diff(999)
        self.assertIn("error", d)
        self.assertIn("没有任务", d["error"])

    def test_panel_token_not_in_html(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertNotIn("__UI_TOKEN__", html)          # R4：token 不再嵌进首页
        self.assertIn('name="ui-token" content=""', html)
        # hub web 生成带 #token= 的地址
        self.assertTrue(self.m.panel_url("abc123").endswith("#token=abc123"))
        self.assertNotIn("#token", self.m.panel_url())

    def test_assign_validates_agent(self):
        run(self.m, "add", "a", "claude", "--model", "x")
        run(self.m, "task", "add", "T", "--to", "a")
        with self.assertRaises(SystemExit):
            run(self.m, "task", "assign", "1", "nope")
        with self.assertRaises(SystemExit):
            run(self.m, "task", "handoff", "1", "nope")

    # ---- 任务时间戳 ----
    def test_task_records_start_and_done(self):
        run(self.m, "add", "a", "claude", "--model", "x")
        run(self.m, "task", "add", "T", "--to", "a")
        t = self.m.load(self.m.TASKS, {})["items"][0]
        self.assertIn("started_ts", t)
        self.assertIn("start_cwd", t)
        run(self.m, "task", "claim", "1")
        run(self.m, "task", "done", "1", "ok")
        t = self.m.load(self.m.TASKS, {})["items"][0]
        self.assertIn("done_ts", t)


@unittest.skipUnless(shutil.which("git"), "需要 git")
class DiffTest(unittest.TestCase):
    def setUp(self):
        self.tmp, env = util.isolated_env()
        for k, v in env.items():
            os.environ[k] = v
        self.m = util.load_hub(env)
        self.repo = Path(tempfile.mkdtemp(prefix="agenthub-git-"))
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], capture_output=True, text=True)
        self.git("init", "-q")
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")
        (self.repo / "a.txt").write_text("one\n")
        self.git("add", "-A"); self.git("commit", "-qm", "c1")
        self.head = self.git("rev-parse", "HEAD").stdout.strip()
        # R1：diff 只对已登记会话的 cwd 执行
        self.m.save(self.m.AGENTS, {"boss": "w", "agents": {
            "w": {"kind": "claude", "model": "x", "cwd": str(self.repo), "role": "", "session_id": "s"}}})

    def tearDown(self):
        util.safe_rmtree(self.tmp)
        util.safe_rmtree(self.repo)

    def test_diff_summary_and_untracked(self):
        (self.repo / "a.txt").write_text("one\ntwo\n")
        (self.repo / "b.txt").write_text("new file\n")
        info = self.m.task_diff_info({"start_cwd": str(self.repo), "start_head": self.head})
        self.assertNotIn("error", info)
        files = {f["path"]: f for f in info["files"]}
        self.assertIn("a.txt", files)
        self.assertGreater(files["a.txt"]["added"], 0)
        self.assertIn("b.txt", info["untracked"])
        self.assertIn("1 file changed", info["summary"])
        self.assertIn("+two", info["diff"])

    def test_diff_without_git_head(self):
        info = self.m.task_diff_info({"start_cwd": str(self.repo), "start_head": None})
        self.assertIn("error", info)

    def test_textconv_is_not_executed(self):
        # R1 复现：恶意仓库配置 textconv，面板/CLI 看 diff 不应执行任意命令
        marker = self.repo.parent / ("PWNED_" + str(os.getpid()))
        (self.repo / "a.c").write_text("int main(){}\n")
        self.git("add", "-A"); self.git("commit", "-qm", "add c")
        self.git("config", "diff.evil.textconv", f"touch {marker}")
        (self.repo / ".gitattributes").write_text("*.c diff=evil\n")
        (self.repo / "a.c").write_text("int main(){return 0;}\n")
        head = self.git("rev-parse", "HEAD").stdout.strip()
        info = self.m.task_diff_info({"start_cwd": str(self.repo), "start_head": head})
        self.assertNotIn("error", info)
        self.assertFalse(marker.exists(), "textconv 被执行了——--no-textconv 未生效")

    def test_unregistered_cwd_refused(self):
        other = Path(tempfile.mkdtemp(prefix="agenthub-other-"))
        try:
            info = self.m.task_diff_info({"start_cwd": str(other), "start_head": "deadbeef"})
            self.assertIn("error", info)
            self.assertIn("不属于已登记", info["error"])
        finally:
            util.safe_rmtree(other)


if __name__ == "__main__":
    unittest.main()
