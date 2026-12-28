from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from multidict import CIMultiDict

from custom_components.netpulse import cloudflare as cf


class Reference(IsolatedAsyncioTestCase):
    def test_timing_and_rates(self):
        headers = CIMultiDict([("Server-Timing", 'cfSpeedEdge;dur=2,cfSpeedWorker;dur="50"'),
                              ("Server-Timing", "cfL4;desc=other")])
        self.assertEqual(cf.timing(headers), .05)
        for raw in ("", "test;dur=NaN", "test;dur=-1"):
            with self.assertRaises(ValueError):
                cf.timing(CIMultiDict({"Server-Timing": raw}))
        self.assertEqual(cf.speed(False, 1000000, .15, .05), 80000000)
        self.assertEqual(cf.speed(True, 1000000, .15, .05), 160000000)
        self.assertEqual(cf.speed(True, 1000000, .25, 0), 32000000)
        self.assertEqual(cf.percentile([100, 50, 200, 30]), 170)

    async def test_full_sequence_with_slow_clock(self):
        result, calls = {}, []
        now = 0

        async def sample(client, host, upload, size):
            nonlocal now
            now += 1
            calls.append((upload, size))
            return 1, .6, .5, upload

        with patch.object(cf, "sample", sample), patch.object(cf, "monotonic", lambda: now):
            for key in ("download", "upload"):
                await cf.run(None, "", key, 512, lambda: None, {}, result)
        self.assertEqual(calls, [(False, 1)]*20 + [(False, 100000)]*10 +
                         [(False, 1000000)]*8 + [(False, 10000000)]*6 +
                         [(False, 25000000)]*4 + [(True, 100000)]*8 +
                         [(True, 1000000)]*6 + [(True, 10000000)]*4)
        self.assertEqual(result["download_seconds"], 28)
        self.assertEqual(result["upload_seconds"], 18)
        self.assertEqual(result["download_bytes"], 169000000)
        self.assertEqual(result["upload_bytes"], 46800000)
        self.assertEqual(result["upload_acknowledged_requests"], 18)
        self.assertEqual(result["download"], 400)
        self.assertEqual(result["upload"], 160)

    async def test_429_stops_immediately(self):
        error = aiohttp.ClientResponseError(None, (), status=429, headers={"Retry-After": "87"})
        with patch.object(cf, "sample", AsyncMock(side_effect=error)) as op:
            with self.assertRaises(aiohttp.ClientResponseError) as caught:
                await cf.run(None, "", "download", 512, lambda: None, {}, {})
            self.assertIs(caught.exception, error)
            op.assert_awaited_once()

    async def test_reject_partial_payload(self):
        client = MagicMock()
        response = client.request.return_value.__aenter__.return_value
        response.status = 200
        response.headers = CIMultiDict({"cf-meta-upload-bytes": "99", "Server-Timing": "x;dur=1"})
        async def empty(size):
            yield b""
        response.content.iter_chunked = empty
        for up in (True, False):
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                await cf.sample(client, "", up, 100)
