import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import aiohttp

from custom_components.netpulse import engine, learning
from custom_components.netpulse.sampling import Samples


class AdaptiveTests(IsolatedAsyncioTestCase):
    async def test_stalled_uploads(self):
        calls = 0

        async def send(*args):
            nonlocal calls
            calls += 1
            if calls <= 3:
                await asyncio.sleep(10)

        stats = {}
        with patch.object(engine, "BLOCK_TIMEOUT", .05), patch.object(engine, "transfer", send):
            await engine.throughput(None, True, 96, streams=12, stats=stats, adaptive=False)
        self.assertEqual(stats["upload_timeouts"], 3)
        self.assertEqual(stats["upload_quality"], "degraded")
        self.assertEqual(stats["upload_bytes"], 90_000_000)
        self.assertEqual(calls, 48)

    async def test_rejected_post_is_charged(self):
        sizes = []

        async def send(client, upload, size, server):
            sizes.append(size)
            if size > 1_000_000:
                raise aiohttp.ClientResponseError(None, (), status=413)

        stats = {}
        with patch.object(engine, "transfer", send):
            await engine.throughput(None, True, 32, streams=4, stats=stats)
        self.assertEqual(len(sizes), 24)
        self.assertEqual(sum(sizes), 28_000_000)
        self.assertEqual(stats["upload_bytes"], 20_000_000)
        self.assertTrue(stats["upload_degraded"])

    async def test_server_failover_and_route_guard(self):
        with patch.object(engine, "transfer", AsyncMock(side_effect=[TimeoutError(), None, None])):
            self.assertEqual(await engine.choose_server(None, "demo", lambda: None),
                             ("demo", 2 * engine.MIB + 1_000_000, 1))
        with patch.object(engine, "transfer", AsyncMock(side_effect=engine.WrongPath())):
            with self.assertRaises(engine.WrongPath):
                await engine.choose_server(None, "demo", lambda: None)
        cfg = {"streams": "auto", "backend": "auto"}
        self.assertNotIn("download", learning.update(cfg, {}, {"download_streams": 16}))

    async def test_dynamic_ramp(self):
        stats = {}
        with patch.object(engine, "transfer", AsyncMock()):
            await engine.throughput(None, False, 128, streams=16, stats=stats,
                                    adaptive=False, dynamic=True)
        self.assertEqual(stats["download_peak_streams"], 16)

    async def test_probe_limits(self):
        for errors in (1, 2):
            op = AsyncMock(side_effect=[TimeoutError()] * errors + [None] * (4 - errors))
            with patch.object(engine, "transfer", op):
                if errors == 1:
                    self.assertEqual(await engine.probe_batch(None, True, [10]*4, None, lambda: None),
                                     (30, 1))
                else:
                    with self.assertRaises(TimeoutError):
                        await engine.probe_batch(None, True, [10]*4, None, lambda: None)

    def test_idle_bins_retained(self):
        s = Samples(7)
        s.add(700, 7, {i: 100 for i in range(7)})
        self.assertFalse(s.extend())
        values, _ = s.summary(7, 700, 7, None)
        self.assertEqual(values["quality"], "stable")
        self.assertEqual(values["measured_bytes"], 600)
        s.bins[2] = 0
        self.assertTrue(s.extend())
        self.assertEqual(s.summary(7, 700, 7, None)[0]["quality"], "variable")
