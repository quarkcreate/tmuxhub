import unittest

import util


class HomePanelTest(unittest.TestCase):
    def test_home_uses_shared_status_and_conversation(self):
        html = (util.ROOT / "ui.html").read_text()
        for token in ("hqStatusbar", "hqConv", "setHqView", "renderStatus(a, \"hqStatusbar\"",
                      'renderConversation(hqBossName(),', "setDeliverd(HQ_STATE && HQ_STATE.deliverd)"):
            self.assertIn(token, html)
        self.assertIn("function deliverdText(on)", html)


if __name__ == "__main__":
    unittest.main()
