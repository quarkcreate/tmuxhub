"""1.0.3-B 第29条：面板备份状态只看 _saver 写的标记，不用面板进程写盘测试。"""
import json
import os
import time
import unittest
from pathlib import Path

import util


class PanelBackupStatusTest(unittest.TestCase):
    def setUp(self):
        self.root, env = util.isolated_root()
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        self.h = util.load_module(util.ROOT / "hub", env)
        self.h.ensure_hq()
        self.ui = util.load_module(util.ROOT / "ui.py", env)
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        cfg = self.ui.hubconfig.load()
        cfg.update(tmp_dir=str(self.tmp), backup_dir=str(self.root / "backup"))
        self.ui.hubconfig.save(cfg)

    def tearDown(self):
        util.safe_rmtree(self.root)

    def _project_backup(self):
        return self.ui.HOME / "state" / "backup.json"

    def test_state_backup_status_follows_saver_marker(self):
        # 面板自己的 backup_root 写盘测试即使失败/不存在，也不影响判断
        self.ui.hubconfig.backup_root = lambda: (_ for _ in ()).throw(AssertionError("不应调用写盘测试"))
        with self.ui.use_project("hq"):
            p = self._project_backup()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"since": time.time() - 10000, "ts": time.time(),
                                     "count": 2, "reason": "push 失败", "last_success": ""}))
            s = self.ui.state()
            self.assertFalse(s["backup_ok"])
            self.assertEqual(s["backup_dir"], str(self.root / "backup"))
            p.unlink()
            self.assertTrue(self.ui.state()["backup_ok"])

    def test_projects_payload_uses_backup_fail_and_panel_warning(self):
        # 与侧栏同源：直接读项目 state 的 backup_fail 标记
        p = self.root / "projects" / "hq" / "state" / "backup.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"since": time.time() - 10000, "ts": time.time(),
                                 "count": 1, "reason": "push 失败", "last_success": ""}))
        self.ui.hubconfig.backup_root = lambda: (_ for _ in ()).throw(AssertionError("不应调用写盘测试"))
        self.ui.hubconfig.panel_warning = lambda: "从面板新开的会话临时文件放本机"
        d = self.ui.projects_payload()
        self.assertFalse(d["backup_ok"])
        self.assertEqual(d["projects"][0]["backup_fail"]["reason"], "push 失败")
        self.assertEqual(d["storage_warning"], "从面板新开的会话临时文件放本机")
        self.assertEqual(d["backup_dir"], str(self.root / "backup"))

    def test_panel_warning_is_one_sentence_and_ignores_backup_dir(self):
        ro = self.root / "readonly"
        ro.mkdir()
        ro.chmod(0o500)
        try:
            cfg = self.ui.hubconfig.load()
            cfg.update(tmp_dir=str(ro), backup_dir=str(self.root / "no-such-disk"))
            self.ui.hubconfig.save(cfg)
            self.assertEqual(self.ui.hubconfig.panel_warning(),
                             "从面板新开的会话临时文件放本机")
            self.assertNotIn("未连接", self.ui.hubconfig.panel_warning())
            # doctor 的完整提示保留（终端进程可自行决定是否要授权）
            self.assertIn("完全磁盘访问", self.ui.hubconfig.storage_warning())
        finally:
            ro.chmod(0o700)

    def test_saver_records_unavailable_backup_dir_without_unconnected_wording(self):
        with self.h.use_project("hq"):
            cfg = self.h.hubconfig.load()
            cfg.update(backup_dir=str(self.root / "no-such-disk"), backup_interval_min=1)
            self.h.hubconfig.save(cfg)
            self.h._backup_if_due()
            f = self.h.backup_failure()
            self.assertTrue(f)
            self.assertIn("备份目录不可用", f["reason"])
            self.assertNotIn("未连接", f["reason"])
            self.assertFalse((self.h.HOME / ".last_backup").exists())

    def test_panel_html_has_no_unconnected_wording(self):
        html = (util.ROOT / "ui.html").read_text()
        self.assertNotIn("未连接", html)
        self.assertNotIn('backup_ok === false', html)


if __name__ == "__main__":
    unittest.main()
