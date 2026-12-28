"""Regression coverage for opt-in routing and compatibility with stored entries."""

import socket
import subprocess
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.netpulse import engine, identity, learning
from custom_components.netpulse.config_flow import form
from custom_components.netpulse.routing import (
    GatewayResolver, WrongPath, check_gateway, ipv4,
)


class VPNTests(IsolatedAsyncioTestCase):
    def test_validation(self):
        for addr in ("10.0.0.1", "172.16.0.1", "192.168.1.1", "100.64.0.1", "1.1.1.1"):
            self.assertEqual(ipv4(addr), addr)
        for addr in ("127.0.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255",
                     "192.0.2.1", "::1", "1.1.1.1; echo x"):
            with self.assertRaises(ValueError):
                ipv4(addr)
        with self.assertRaises(ValueError):
            ipv4("10.0.0.1", public=True)

    def test_legacy_identity_and_learning(self):
        cfg = form(["eth0"], {})({"name": "Fiber", "asn": 123, "streams": "auto"})
        old = [cfg.get(k) for k in ("interface", "asn", "guard", "required_state", "ping_host")]
        self.assertEqual(identity(cfg), old)
        signature = [cfg.get(k) for k in (
            "interface", "asn", "backend", "server", "profile", "limit", "adaptive"
        )]
        saved = {"signature": signature, "download": {"samples": {"4": [200]}}}
        self.assertEqual(learning.current(cfg, saved), {"signature": signature})
        saved["download"] = {"lanes": 4}
        self.assertEqual(learning.current(cfg, saved), saved)
        self.assertEqual(identity(dict(cfg, source_ip="", gateway="")), old)
        for key, value in (("source_ip", "192.168.1.5"), ("gateway", "192.168.1.1"),
                           ("expected_ip", "1.1.1.1")):
            new = dict(cfg, **{key: value})
            self.assertNotEqual(identity(new), old)
            self.assertNotIn("download", learning.current(new, saved))

    def test_bind_source(self):
        with patch.object(engine.socket, "socket") as make:
            sock = make.return_value
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM, socket.SOCK_RAW):
                engine.bound_socket("tun0", (socket.AF_INET, kind, 0), "10.0.0.2")
                sock.bind.assert_called_with(("10.0.0.2", 0))
                sock.setsockopt.assert_called_with(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tun0\0")
            sock.bind.side_effect = OSError("address absent")
            with self.assertRaises(OSError):
                engine.bound_socket("tun0", (socket.AF_INET, socket.SOCK_STREAM, 0), "10.0.0.2")
            sock.close.assert_called_once()

    def test_route_check(self):
        with patch("custom_components.netpulse.routing.subprocess.run") as run:
            run.return_value.stdout = "1.1.1.1 via 10.0.0.1 dev eth0 src 10.0.0.2"
            check_gateway("eth0", "1.1.1.1", "10.0.0.2", "10.0.0.1")
            self.assertEqual(run.call_args.args[0], [
                "ip", "-4", "route", "get", "1.1.1.1", "from", "10.0.0.2", "oif", "eth0"
            ])
            with self.assertRaises(WrongPath):
                check_gateway("eth0", "1.1.1.1", None, "10.0.0.9")
            run.return_value.stdout = "1.1.1.1 dev eth0"
            with self.assertRaises(WrongPath):
                check_gateway("eth0", "1.1.1.1", None, "10.0.0.1")
            run.side_effect = subprocess.TimeoutExpired("ip", 3)
            with self.assertRaises(WrongPath):
                check_gateway("eth0", "1.1.1.1", None, "10.0.0.1")

    async def test_resolver_checks_each_destination(self):
        from aiohttp.resolver import ThreadedResolver
        entries = [{"host": "1.1.1.1"}, {"host": "8.8.8.8"}]
        resolver = GatewayResolver("eth0", "10.0.0.2", "10.0.0.1")
        with (
            patch.object(ThreadedResolver, "resolve", AsyncMock(return_value=entries)),
            patch("custom_components.netpulse.routing.check_gateway") as check,
        ):
            self.assertEqual(await resolver.resolve("example.org", 443), entries)
            self.assertEqual(check.call_count, 2)
            check.side_effect = WrongPath("Gateway mismatch")
            with self.assertRaises(WrongPath):
                await resolver.resolve("example.org", 443)
        await resolver.close()

    async def test_exact_ip(self):
        client = MagicMock()
        response = client.get.return_value.__aenter__.return_value
        response.status = 200
        response.json = AsyncMock(return_value={"ip": "1.1.1.1", "org": "AS123 Example"})
        self.assertEqual(await engine.verify(client, 123, expected_ip="1.1.1.1"), "Example")
        with self.assertRaises(WrongPath):
            await engine.verify(client, 123, expected_ip="8.8.8.8")
        with self.assertRaises(engine.WrongProvider):
            await engine.verify(client, 456, expected_ip="1.1.1.1")

    async def test_strict_check_and_private_ping(self):
        cfg = dict(interface="tun0", asn=123, limit=4, ping_host="10.0.0.1",
                   source_ip="10.0.0.2", expected_ip="1.1.1.1")
        for failure_stage in (0, 1, 2, None):
            checks = ["ISP", "ISP", "ISP"]
            if failure_stage is not None:
                checks[failure_stage] = WrongPath("Public IP mismatch")
            with (
                patch.object(engine, "session") as session,
                patch.object(engine, "verify", AsyncMock(side_effect=checks)) as verify,
                patch.object(engine, "probes", AsyncMock(return_value={})) as probes,
                patch.object(engine.cloudflare, "sample", AsyncMock(return_value=(.1,.05,.01,False))) as transfer,
            ):
                if failure_stage is None:
                    result = await engine.measure(cfg, lambda: None)
                    self.assertEqual(result["download_bytes"], 4000000)
                    self.assertEqual(verify.await_count, 3)
                else:
                    with self.assertRaises(WrongPath):
                        await engine.measure(cfg, lambda: None)
                if failure_stage == 0:
                    transfer.assert_not_awaited()
                    probes.assert_not_awaited()
                else:
                    probes.assert_awaited_once_with("tun0", "10.0.0.1", "10.0.0.2")
                self.assertTrue(all(c.kwargs["source_ip"] == "10.0.0.2" for c in session.call_args_list))
                self.assertTrue(all(c.kwargs["expected_ip"] == "1.1.1.1" for c in verify.call_args_list))
