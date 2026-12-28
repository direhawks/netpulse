import json
import unittest

from custom_components.netpulse import learning


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {"streams": "auto", "limit": 512, "interface": "eth0"}

    def trained(self):
        result = {"download": 400, "upload": 15}
        return json.loads(json.dumps(learning.update(self.cfg, {}, result)))

    def test_one_run_no_rotation(self):
        state = self.trained()
        for _ in range(12):
            self.assertEqual(learning.planned(self.cfg, state, "download"), 4)
            self.assertEqual(learning.planned(self.cfg, state, "upload"), 2)
            state = learning.update(self.cfg, state, {"download": 100, "upload": 10})
        state = learning.update(self.cfg, state, {"download": 8, "upload": 50,
                                                  "download_degraded": True})
        self.assertEqual(learning.planned(self.cfg, state, "download"), 4)
        self.assertEqual(learning.planned(self.cfg, state, "upload"), 4)

    def test_isolation(self):
        state = self.trained()
        other = learning.current(dict(self.cfg, interface="wifi"), state)
        self.assertNotIn("download", other)
        changed = learning.current(dict(self.cfg, upload_streams="4"), state)
        self.assertNotIn("upload", changed)
        self.assertEqual(changed["download"]["lanes"], 4)
        self.assertEqual(learning.current(dict(self.cfg, hours="6"), state), state)
        self.assertNotIn("download", learning.current(dict(self.cfg, limit=64), state))

    def test_small_librespeed_budget(self):
        cfg = dict(self.cfg, backend="librespeed", limit=4)
        self.assertEqual(learning.planned(cfg, {}, "download"), 3)
