import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.netpulse import engine
from custom_components.netpulse.config_flow import backend_url


class Profiles(IsolatedAsyncioTestCase):
    def test_servers(self):
        self.assertEqual(
            backend_url("https://example.org/backend/"), "https://example.org/backend"
        )
        for value in (
            "",
            "http://example.org",
            "https://a:b@example.org",
            "https://example.org/?x=1",
        ):
            with self.assertRaises(ValueError):
                backend_url(value)

    async def test_parallel(self):
        for profile in engine.PROFILES:
            for streams in (4, 8, 12, 16):
                active = peak = 0

                async def send(*args):
                    nonlocal active, peak
                    active += 1
                    peak = max(active, peak)
                    await asyncio.sleep(0)
                    active -= 1

                stats = {}
                with patch.object(engine, "transfer", send):
                    await engine.throughput(
                        None, True, 17, streams=streams, profile=profile, stats=stats
                    )
                self.assertEqual(peak, streams)
                self.assertEqual(stats["upload_bytes"], 17000000)

    async def test_adaptive(self):
        for adaptive in (True, False):
            with patch.object(engine, "transfer", AsyncMock()) as op:
                await engine.throughput(None, True, 64, adaptive=adaptive)
            self.assertEqual(
                any(c.args[2] > 2000000 for c in op.call_args_list), adaptive
            )

    async def test_http(self):
        totals = {"down": 0, "up": 0}

        async def handler(request):
            if request.method == "POST":
                data = await request.read()
                if len(data) != request.content_length:
                    raise web.HTTPBadRequest
                totals["up"] += len(data)
                return web.Response()
            n = (
                int(request.query["bytes"])
                if "bytes" in request.query
                else engine.MIB * int(request.query["ckSize"])
            )
            totals["down"] += n
            return web.Response(body=bytes(n))

        app = web.Application(client_max_size=9000000)
        for key in ("__up", "__down", "garbage.php", "empty.php"):
            app.router.add_route("*", "/" + key, handler)
        async with TestServer(app) as srv:
            base = str(srv.make_url("/")).rstrip("/")
            for libre, profile in ((False, "normal"), (True, "quick"), (False, "precise")):
                cfg = {
                    "interface": "eth0",
                    "asn": 123,
                    "limit": 5,
                    "profile": profile,
                    "ping_host": "1.1.1.1",
                }
                if profile == "precise":
                    cfg.update(streams="auto", upload_streams="8")
                if libre:
                    cfg.update(
                        backend="librespeed", server=base, profile="quick", streams="8"
                    )
                totals.update(down=0, up=0)
                with (
                    patch.object(engine, "HOST", base),
                    patch.object(
                        engine,
                        "session",
                        side_effect=lambda *_: aiohttp.ClientSession(),
                    ),
                    patch.object(
                        engine, "verify", AsyncMock(return_value="ISP")
                    ) as check,
                    patch.object(engine, "probes", AsyncMock(return_value={})),
                ):
                    result = await engine.measure(cfg, lambda: None)
                if profile == "precise":
                    self.assertEqual(result["upload_streams"], 8)
                    self.assertIn(result["download_streams"], (4, 8, 12, 16))
                    self.assertEqual(result["download_calibration_bytes"], 8000000)
                self.assertEqual(check.await_count, 2)
                self.assertEqual(
                    result["download_bytes"], 4 * engine.MIB if libre else 5000000
                )
                self.assertEqual(result["upload_bytes"], 5000000)
                self.assertEqual(
                    result["data_used"], round(sum(totals.values()) / 1000000, 3)
                )
                self.assertEqual(result["profile"], profile)
                self.assertGreater(result["duration"], 0)

    async def test_identity_fallback_and_quota(self):
        from unittest.mock import MagicMock

        for status in (200, 503, 429):
            client = MagicMock()
            primary, fallback = MagicMock(), MagicMock()
            primary.status = status
            primary.text = AsyncMock(return_value="AS123 Example\n")
            fallback.status = 200
            fallback.json = AsyncMock(return_value={"org": "AS123 Example"})
            client.get.return_value.__aenter__.side_effect = [primary, fallback]
            if status == 429:
                with self.assertRaises(aiohttp.ClientResponseError):
                    await engine.provider(client)
            else:
                self.assertEqual(await engine.provider(client), (123, "Example"))
            self.assertEqual(client.get.call_count, 2 if status == 503 else 1)

    async def test_calibration(self):
        self.assertEqual(engine.stream_modes({"streams": "12"})["upload"], "12")
        self.assertEqual(engine.stream_modes({"streams": "16", "upload_streams": "8"}),
                         {"download": "16", "upload": "8"})
        with patch.object(engine, "transfer", AsyncMock()) as probe, patch.object(
            engine, "monotonic", side_effect=[0, 4, 4, 5]
        ):
            selected, used = await engine.calibrate(
                None, False, 250000, None, lambda: None, 512000000
            )
        self.assertEqual(selected, 8)
        self.assertEqual(used, 8000000)
        self.assertEqual(probe.await_count, 12)

    async def test_403_bounded_recovery(self):
        stats = {}
        accepted = []

        async def send(client, upload, size, server):
            await asyncio.sleep(0)
            if size > 2000000:
                raise aiohttp.ClientResponseError(None, (), status=403)
            accepted.append(size)

        with patch.object(engine, "transfer", send):
            await engine.throughput(None, False, 128, stats=stats)
            self.assertEqual(stats["download_fallback"], "HTTP 403")
            self.assertEqual(sum(accepted), 128000000)
            self.assertEqual(stats["download_bytes"], sum(accepted))
        with patch.object(engine, "transfer", AsyncMock(
            side_effect=aiohttp.ClientResponseError(None, (), status=403)
        )), self.assertRaises(aiohttp.ClientResponseError):
            await engine.throughput(None, False, 128)

    async def test_learned_counts_skip_extra_transfers(self):
        cfg = dict(interface="eth0", asn=123, limit=64, ping_host="1.1.1.1",
                   streams="auto", upload_streams="auto")
        with (
            patch.object(engine, "session"),
            patch.object(engine, "verify", AsyncMock(return_value="ISP")),
            patch.object(engine, "probes", AsyncMock(return_value={})),
            patch.object(engine, "transfer", AsyncMock()),
            patch.object(engine, "calibrate", AsyncMock()) as calibration,
        ):
            result = await engine.measure(cfg, lambda: None, plans={"download": 16, "upload": 8})
        calibration.assert_not_awaited()
        self.assertEqual(result["download_streams"], 16)
        self.assertEqual(result["upload_streams"], 8)
        self.assertEqual(result["warmup_bytes"], 800000)
