"""LibreSpeed protocol, real socket traffic, time and budget invariants."""

import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.netpulse import librespeed as ls
from custom_components.netpulse.routing import WrongPath


class LibreSpeed(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sizes = []
        self.failure = 0

        async def handle(req):
            if self.failure:
                return web.Response(status=self.failure, headers={"Retry-After": "120"})
            if req.method == "POST":
                data = await req.read()
                self.sizes.append(len(data))
                return web.Response()
            if "ckSize" not in req.query:
                return web.Response()
            n = int(req.query["ckSize"])
            self.sizes.append(n)
            if n == 100:
                if getattr(self, "stall", False):
                    await asyncio.sleep(.2)
                    return web.Response()
                response = web.StreamResponse()
                await response.prepare(req)
                await response.write(bytes(ls.MIB))
                await asyncio.sleep(.6)
                return response
            return web.Response(body=bytes(n * ls.MIB))

        app = web.Application(client_max_size=2*ls.MIB)
        for path in ("/empty.php", "/garbage.php"):
            app.router.add_route("*", path, handle)
        self.server = TestServer(app)
        await self.server.start_server()
        self.base = str(self.server.make_url("/")).rstrip("/")
        self.client = aiohttp.ClientSession(raise_for_status=True)

    async def asyncTearDown(self):
        await self.client.close()
        await self.server.close()

    async def phase(self, key, cap, guard=lambda: None):
        result = {}
        await ls.run(self.client, self.base, key, cap, guard, {}, result)
        return result

    def test_defaults(self):
        self.assertEqual((ls.LANES, ls.WINDOW, ls.STAGGER), (3, 15, .2))

    async def test_odd_decimal_budget(self):
        result = await self.phase("download", 5)
        self.assertEqual(result["download_bytes"], 4*ls.MIB)
        self.assertEqual(self.sizes, [1]*4)
        self.assertTrue(result["download_budget_limited"])
        self.assertEqual(result["download_quality"], "short")

    async def test_upload_blocks(self):
        result = await self.phase("upload", 6)
        self.assertEqual(sum(self.sizes), 6_000_000)
        self.assertEqual(max(self.sizes), ls.MIB)
        self.assertEqual(result["upload_requests"], len(self.sizes))

    async def test_window_counts_inflight_download(self):
        with patch.object(ls, "WINDOW", .36), patch.object(ls, "STAGGER", .01):
            result = await self.phase("download", 0)
        self.assertEqual(self.sizes, [100]*3)
        self.assertEqual(result["download_streams"], 3)
        self.assertEqual(result["download_bytes"], 3*ls.MIB)
        self.assertEqual(result["download_quality"], "complete")

    async def test_no_result_on_empty_window(self):
        self.stall = True
        with patch.object(ls, "WINDOW", .05), patch.object(ls, "STAGGER", .01):
            with self.assertRaisesRegex(ValueError, "No data"):
                await self.phase("download", 0)

    async def test_immediate_quota_stop(self):
        self.failure = 429
        with self.assertRaises(aiohttp.ClientResponseError) as err:
            await self.phase("download", 10)
        self.assertEqual(err.exception.headers["Retry-After"], "120")

    async def test_guard(self):
        def stop():
            raise WrongPath()
        with self.assertRaises(WrongPath):
            await self.phase("upload", 4, stop)
        self.assertFalse(self.sizes)

    async def test_selection(self):
        diag = {}
        with patch.object(ls, "PUBLIC", (self.base, self.base)):
            chosen = await ls.select(self.client, lambda: None, diag)
        self.assertEqual(chosen, self.base)
        self.assertEqual(diag["selection_requests"], 4)

    async def test_cancel_workers(self):
        task = asyncio.create_task(self.phase("download", 0))
        await asyncio.sleep(.03)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(any("run.<locals>.worker" in repr(t.get_coro()) for t in asyncio.all_tasks()))

    async def test_bound_vpn_ignores_retired_controls(self):
        from unittest.mock import AsyncMock
        from custom_components.netpulse import engine

        cfg = dict(interface="eth0", asn=123, backend="librespeed", server=self.base,
                   limit=5, source_ip="10.0.0.2", gateway="10.0.0.1",
                   expected_ip="1.1.1.1", ping_host="10.0.0.1", streams="16",
                   upload_streams="12", adaptive=False, profile="quick")
        def session(*args, **kwargs):
            self.assertEqual(args[0], "eth0")
            self.assertEqual(kwargs, {"source_ip": "10.0.0.2", "gateway": "10.0.0.1"})
            return aiohttp.ClientSession()
        with (
            patch.object(engine, "session", session),
            patch.object(engine, "check_gateway") as route,
            patch.object(engine, "verify", AsyncMock(return_value="ISP")) as verify,
            patch.object(engine, "probes", AsyncMock(return_value={})),
        ):
            result = await engine.measure(cfg, lambda: None)
        self.assertEqual(verify.await_count, 3)
        self.assertEqual(route.call_count, 2)
        self.assertEqual(result["window_seconds"], 15)
        self.assertEqual(result["quality"], "short")
        self.assertEqual(result["test_server"], self.base)
        self.assertEqual(result["data_used"], 9.194)
