import json
import os
import unittest
from pathlib import Path

import util


class AgyRecommendTest(unittest.TestCase):
    def test_agy_never_recommended(self):
        tmp, env = util.isolated_env()
        home = Path(tmp) / "home"
        (home / ".gemini").mkdir(parents=True)
        (home / ".gemini" / "google_accounts.json").write_text("{}")
        try:
            h = util.load_hub(env)
            d = h.detect_connections(which=lambda c: "/x/agy" if c == "agy" else None,
                                     http_ok=lambda *a, **k: False,
                                     key_get=lambda pid: False, home=home)
            self.assertNotEqual(d["recommend"], "agy")
            self.assertTrue(next(i for i in d["items"] if i["id"] == "agy")["available"])
        finally:
            util.safe_rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
