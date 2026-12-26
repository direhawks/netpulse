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
            for libre in (False, True):
                cfg = {
                    "interface": "eth0",
                    "asn": 123,
                    "limit": 5,
                    "ping_host": "1.1.1.1",
                }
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
                self.assertEqual(check.await_count, 2)
                self.assertEqual(
                    result["download_bytes"], 4 * engine.MIB if libre else 5000000
                )
                self.assertEqual(result["upload_bytes"], 5000000)
                self.assertEqual(
                    result["data_used"], round(sum(totals.values()) / 1000000, 3)
                )
                self.assertEqual(result["profile"], "quick" if libre else "normal")
                self.assertGreater(result["duration"], 0)
