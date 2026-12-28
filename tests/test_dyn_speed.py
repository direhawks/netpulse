import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import aiohttp

from custom_components.netpulse import engine, learning
from custom_components.netpulse.routing import WrongPath, exit_target, resolve_exit


class DynamicExit(IsolatedAsyncioTestCase):
    def test_syntax(self):
        self.assertEqual(exit_target(" VPN.Example.org. "), "vpn.example.org")
        for value in ("10.0.0.1", "127.1", "256.0.0.1", "bad..net", "x:12",
                      "a.-b.org", "localhost", "::1", "x@y.org", "a.net?q",
                      "https://a.org", "a.net/", "a.org:80", "x"*64+".org"):
            with self.assertRaises(ValueError):
                exit_target(value)

    async def test_resolver(self):
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", AsyncMock()) as dns:
            self.assertEqual(await resolve_exit("1.1.1.1"), "1.1.1.1")
            dns.assert_not_called()
            for addresses in ([], ["192.168.1.1"], ["1.1.1.1", "8.8.8.8"],
                              ["1.1.1.1", "10.0.0.1"]):
                dns.return_value = [(0, 0, 0, "", (ip, 0)) for ip in addresses]
                with self.assertRaises(WrongPath):
                    await resolve_exit("vpn.example.org")
            for error in (TimeoutError(), OSError()):
                dns.side_effect = error
                with self.assertRaises(WrongPath):
                    await resolve_exit("vpn.example.org")

    async def test_pinned_per_run(self):
        cfg = dict(interface="eth0", asn=123, limit=4, ping_host="1.1.1.1",
                   expected_ip="vpn.example.org")
        with (
            patch.object(asyncio.get_running_loop(), "getaddrinfo", AsyncMock()) as dns,
            patch.object(engine, "session"),
            patch.object(engine, "verify", AsyncMock(return_value="ISP")) as verify,
            patch.object(engine, "probes", AsyncMock(return_value={})),
            patch.object(engine.cloudflare, "sample", AsyncMock(return_value=(.1,.05,.01,False))) as transfer,
        ):
            dns.return_value = []
            with self.assertRaises(WrongPath):
                await engine.measure(cfg, lambda: None)
            transfer.assert_not_called()
            for ip in ("1.1.1.1", "8.8.8.8"):
                dns.return_value = [(0, 0, 0, "", (ip, 0))] * 2
                await engine.measure(cfg, lambda: None)
                self.assertEqual([c.kwargs["expected_ip"] for c in verify.await_args_list],
                                 [ip] * 3)
                verify.reset_mock()
            self.assertEqual(dns.await_count, 3)


class Samples(IsolatedAsyncioTestCase):
    async def test_recovery_within_budget(self):
        stats = {}
        with patch.object(engine, "transfer", AsyncMock(
            side_effect=[aiohttp.ServerDisconnectedError()] + [0.2] * 9
        )) as send:
            await engine.throughput(None, True, 20, streams=1, adaptive=False, stats=stats)
        self.assertEqual(sum(call.args[2] for call in send.await_args_list), 20000000)
        self.assertEqual(stats["upload_bytes"], 18000000)
        self.assertEqual(stats["upload_retries"], 1)
        self.assertEqual(stats["upload_max_response_wait_seconds"], 0.2)
        self.assertTrue(stats["upload_degraded"])
        cfg = dict(streams="auto", limit=20)
        self.assertNotIn("upload", learning.update(cfg, {}, stats))

    async def test_insufficient_or_repeated_failure(self):
        for errors in ([TimeoutError(), None], [TimeoutError(), TimeoutError()]):
            with patch.object(engine, "transfer", AsyncMock(side_effect=errors)), self.assertRaises(TimeoutError):
                await engine.throughput(None, True, 4, streams=1, adaptive=False)
        with patch.object(engine, "transfer", AsyncMock(
            side_effect=aiohttp.ClientResponseError(None, (), status=429)
        )) as send, self.assertRaises(aiohttp.ClientResponseError):
            await engine.throughput(None, True, 20, streams=1)
        send.assert_awaited_once()

    async def test_late_block_and_idle_intervals(self):
        now = 0
        async def send(*args):
            nonlocal now
            now += 0.0625 if now < 0.5625 else 10
        stats = {}
        with patch.object(engine, "monotonic", lambda: now), patch.object(engine, "transfer", send):
            speed = await engine.throughput(None, True, 20, streams=1,
                                            adaptive=False, stats=stats, profile="quick")
        self.assertEqual(speed, 48)
        self.assertEqual(stats["upload_intervals_mbps"], [144, 0, 0])
        self.assertEqual(stats["upload_bytes"], 20000000)
        self.assertEqual(stats["upload_measured_bytes"], 18000000)
        self.assertTrue(stats["upload_degraded"])

    async def test_normal_drain_preserves_learning(self):
        now = 0

        async def send(*args):
            nonlocal now
            now += 0.3125

        stats = {}
        with patch.object(engine, "monotonic", lambda: now), patch.object(engine, "transfer", send):
            speed = await engine.throughput(None, True, 20, streams=1,
                                            adaptive=False, stats=stats, profile="quick")
        self.assertEqual(speed, 51.2)
        self.assertFalse(stats["upload_degraded"])
        self.assertEqual(stats["upload_measured_bytes"], 20000000)
