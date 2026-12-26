import socket
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.netpulse import engine


class NetworkTests(IsolatedAsyncioTestCase):
    async def test_fallback(self):
        with patch.object(
            engine, "sample", side_effect=[PermissionError(), [4, 6, 8]]
        ) as sample:
            result = await engine.probes("wlan0", "1.1.1.1")
        sample.assert_called_with("wlan0", "1.1.1.1", socket.SOCK_RAW)
        self.assertEqual((result["ping"], result["jitter"], result["loss"]), (6, 2, 70))

    async def test_denied(self):
        with patch.object(engine, "sample", side_effect=PermissionError("denied")):
            result = await engine.probes("end0", "1.1.1.1")
        self.assertIn("denied", result["probe_error"])
        self.assertIsNone(result["loss"])
        self.assertEqual(engine.statistics_for([])["loss"], 100)

    def test_wire(self):
        for kind in (socket.SOCK_RAW, socket.SOCK_DGRAM):
            sock = MagicMock()

            def receive(n, sock=sock, kind=kind):
                packet, addr = sock.sendto.call_args.args
                head = b"\x45" + bytes(19) if kind == socket.SOCK_RAW else b""
                return head + bytes(6) + packet[6:], addr

            sock.recvfrom.side_effect = receive
            with (
                patch.object(engine, "bound_socket", return_value=sock),
                patch.object(engine.time, "sleep"),
            ):
                self.assertEqual(len(engine.sample("wlan0", "1.1.1.1", kind)), 10)
            sock.close.assert_called_once()

    async def test_gigabit_budget(self):
        for upload in (True, False):
            with patch.object(engine, "transfer", AsyncMock()) as transfer:
                await engine.throughput(None, upload, 128)
            self.assertLess(transfer.await_count, 32)
            self.assertEqual(sum(c.args[2] for c in transfer.call_args_list), 128000000)

    async def test_real_loopback(self):
        result = await engine.probes("lo", "127.0.0.1")
        if result.get("probe_error"):
            self.skipTest(result["probe_error"])
        self.assertEqual(result["probe_replies"], 10)
        self.assertIsNotNone(result["jitter"])
