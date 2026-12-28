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
                return web.Response(headers={"Server-Timing": "cfSpeedWorker;dur=0.1"})
            n = (
                int(request.query["bytes"])
                if "bytes" in request.query
                else engine.MIB * int(request.query["ckSize"])
            )
            totals["down"] += n
            return web.Response(body=bytes(n), headers={"Server-Timing": "cfSpeedWorker;dur=0.1"})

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
                    self.assertEqual(result["upload_streams"], 1)
                    self.assertEqual(result["download_streams"], 1)
                    self.assertNotIn("download_calibration_bytes", result)
                self.assertEqual(check.await_count, 2)
                self.assertEqual(
                    result["download_bytes"], 4 * engine.MIB if libre else 5000000
                )
                self.assertEqual(result["upload_bytes"], 5000000 if libre else 4800000)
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

    async def test_large_budget_request_bound(self):
        for upload in (True, False):
            key = "upload" if upload else "download"
            stats = {}
            with patch.object(engine, "transfer", AsyncMock()) as op:
                await engine.throughput(None, upload, 512, dynamic=True, stats=stats)
            self.assertLessEqual(op.await_count, 24)
            self.assertEqual(stats[key + "_requests"], op.await_count)
            self.assertEqual(stats[key + "_bytes"], sum(c.args[2] for c in op.call_args_list))
            if not upload:
                self.assertEqual(stats["download_bytes"], 512000000)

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
            self.assertTrue(stats["download_request_limit_reached"])
            self.assertGreater(sum(accepted), 0)
            self.assertLessEqual(stats["download_requests"], 24)
            self.assertEqual(stats["download_bytes"], sum(accepted))
        with patch.object(engine, "transfer", AsyncMock(
            side_effect=aiohttp.ClientResponseError(None, (), status=403)
        )), self.assertRaises(aiohttp.ClientResponseError):
            await engine.throughput(None, False, 128)

    async def test_first_run_has_no_extra_calibration(self):
        cfg = dict(interface="eth0", asn=123, limit=64, ping_host="1.1.1.1",
                   streams="auto", upload_streams="auto")
        with (
            patch.object(engine, "session"),
            patch.object(engine, "verify", AsyncMock(return_value="ISP")),
            patch.object(engine, "probes", AsyncMock(return_value={})),
            patch.object(engine.cloudflare, "sample", AsyncMock(return_value=(.1,.05,.01,False))) as op,
        ):
            result = await engine.measure(cfg, lambda: None)
        self.assertEqual(result["test_requests"], op.await_count)
        self.assertEqual(result["warmup_bytes"], 0)
        self.assertEqual(result["download_streams"], 1)
        self.assertEqual(result["upload_streams"], 1)
        self.assertEqual(result["download_bytes"], 59_000_000)
        self.assertTrue(result["download_budget_limited"])

    async def test_auto_pins_one_backend_after_preflight(self):
        cfg = dict(interface="eth0", asn=123, limit=4, ping_host="1.1.1.1",
                   streams="auto", backend="auto", server="https://example.org/backend")
        calls = []

        async def send(client, upload, size, server):
            calls.append(server)
            if server is None:
                raise aiohttp.ClientResponseError(None, (), status=429)

        diag = {}
        with (
            patch.object(engine, "session"),
            patch.object(engine, "verify", AsyncMock(return_value="ISP")),
            patch.object(engine, "probes", AsyncMock(return_value={})),
            patch.object(engine, "transfer", send),
        ):
            result = await engine.measure(cfg, lambda: None, diag)
        self.assertEqual(calls.count(None), 1)
        self.assertIn("cloudflare", diag["limits"])
        self.assertEqual(result["test_server"], cfg["server"])
        self.assertEqual(result["selection_requests"], 3)
        self.assertEqual(result["test_requests"], len(calls))
        self.assertEqual(result["upload_warmup_requests"], 0)
