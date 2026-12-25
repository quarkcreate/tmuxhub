import os
import tempfile
import unittest
from pathlib import Path

import util


class IsolationGuard(unittest.TestCase):
    def test_default_roots_are_temp(self):
        for key in ("AGENTHUB_ROOT", "HUB_HOME"):
            p = Path(os.environ[key]).resolve()
            self.assertTrue(p == util.SAFE_BASE or util.SAFE_BASE in p.parents, (key, p))

    def test_safe_rmtree_allows_temp_subdir(self):
        d = Path(tempfile.mkdtemp(prefix="agenthub-safe-"))
        (d / "x").write_text("1")
        util.safe_rmtree(d)
        self.assertFalse(d.exists())

    def test_safe_rmtree_refuses_roots(self):
        with self.assertRaises(RuntimeError):
            util.safe_rmtree(util.SAFE_BASE)
        with self.assertRaises(RuntimeError):
            util.safe_rmtree("/tmp")

    def test_safe_rmtree_refuses_outside(self):
        with self.assertRaises(RuntimeError):
            util.safe_rmtree(str(Path.home() / "agenthub"))  # 只拒绝，不删除


if __name__ == "__main__":
    unittest.main()
