import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch


from custom_components.netpulse import engine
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
