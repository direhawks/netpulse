import json
import unittest

from custom_components.netpulse import learning


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"streams": "auto", "limit": 512, "interface": "eth0"}

    def trained(self):
        state = {}
        for i in range(12):
            down, up = (learning.planned(self.cfg, state, k) or 8
                        for k in ("download", "upload"))
            result = {
                "download_streams": down, "upload_streams": up,
                "download": 900 if down == 16 else 710,
                "upload": 890 if up == 8 else 900 if up == 12 else 680,
            }
            state = json.loads(json.dumps(learning.update(self.cfg, state, result)))
        return state

    def test_select_and_relearn_only_one_direction(self):
        state = self.trained()
        self.assertEqual(state["download"]["selected"], 16)
        self.assertEqual(state["upload"]["selected"], 8)
        for rate in [500, 900, 600, 650, 660]:
            state = learning.update(self.cfg, state, {
                "download": rate, "download_streams": 16,
                "upload": 880, "upload_streams": 8,
            })
            if rate != 660:
                self.assertEqual(state["download"]["selected"], 16)
        self.assertIsNone(learning.planned(self.cfg, state, "download"))
        self.assertEqual(learning.planned(self.cfg, state, "upload"), 8)

    def test_isolation(self):
        state = self.trained()
        other = learning.current(dict(self.cfg, interface="wifi"), state)
        self.assertNotIn("download", other)
        changed = learning.current(dict(self.cfg, upload_streams="4"), state)
        self.assertNotIn("upload", changed)
        self.assertEqual(changed["download"]["selected"], 16)
        self.assertEqual(learning.current(dict(self.cfg, hours="6"), state), state)
        self.assertNotIn("download", learning.current(dict(self.cfg, limit=64), state))

    def test_small_librespeed_budget(self):
        cfg = dict(self.cfg, backend="librespeed", limit=4)
        self.assertEqual(learning.planned(cfg, {}, "download"), 3)
