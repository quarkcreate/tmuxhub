import unittest
from pathlib import Path

import util


class Smoke(unittest.TestCase):
    def test_home_follows_env(self):
        tmp, env = util.isolated_env()
        hub = util.load_hub(env)
        self.assertEqual(Path(hub.HOME), Path(tmp))
        self.assertEqual(hub.SESSION, env["HUB_SESSION"])

    def test_required_files_present(self):
        for name in ("hub", "hubquota.py", "ui.py", "ui.html", "HUB.md"):
            self.assertTrue((util.ROOT / name).exists(), name)

    @unittest.skipUnless(util.IS_DARWIN, "launchd plist 模板仅 macOS")
    def test_plist_templates_are_templates(self):
        for name in ("local.tmuxhub.plist.template", "local.tmuxhub-ui.plist.template"):
            text = (util.ROOT / "templates" / name).read_text()
            self.assertIn("__HUB_HOME__", text)
            self.assertNotRegex(text, r"/Users/(?!you/)\w+/")


if __name__ == "__main__":
    unittest.main()
