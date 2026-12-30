"""Private iPerf3 measurements, real SSH pinning, and transfer safety."""
import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, MagicMock, patch

import asyncssh

from custom_components.netpulse import iperf, quota, Runner
from custom_components.netpulse.routing import WrongPath
from homeassistant.util import dt as dt_util

TARGET = "10.0.0.1"  # fictional test destination
PATH = ("eth0", "192.0.2.2", "192.0.2.1")


def report(target=TARGET, reverse=False, **changes):
    result = {
        "start": {"test_start": {"protocol": "TCP", "num_streams": 4, "duration": 10,
                                  "reverse": int(reverse)},
                  "connected": [{"remote_host": target, "remote_port": 5201}] * 4},
        "end": {"sum_received": {"bits_per_second": 262000000, "seconds": 10, "bytes": 327500000},
                "sum_sent": {"retransmits": 1079}},
    }
    result.update(changes)
    return json.dumps(result).encode()


class IperfTests(IsolatedAsyncioTestCase):
    def test_validation_and_result(self):
        for raw in ("", "example.com", "1.1.1.1", "127.0.0.1", "10.0.0.1;id", "169.254.1.1"):
            with self.assertRaises(ValueError):
                iperf.host(raw)
        self.assertEqual(iperf.host(TARGET), TARGET)
        self.assertEqual(iperf.parse(report(), TARGET, False), (262, 327500000, 1079))
        for bad in (b"{}", b"[]", b"invalid", report(reverse=True),
                    report(target="10.0.0.2"), report(error="failure"),
                    report(end={"sum_received":{"bits_per_second": float("nan"),"seconds":10,"bytes":10},
                                "sum_sent":{"retransmits":0}})):
            with self.assertRaises(iperf.IperfError):
                iperf.parse(bad, TARGET, False)

    async def test_route_not_changed(self):
        with patch.object(iperf, "route", side_effect=[PATH, PATH]):
            self.assertEqual(await iperf.verify_route(TARGET), PATH)
        with patch.object(iperf, "route", side_effect=[PATH, ("wlan0", PATH[1], PATH[2])]):
            with self.assertRaises(WrongPath):
                await iperf.verify_route(TARGET)
        with patch.object(iperf.subprocess, "run", return_value=SimpleNamespace(
                stdout="10.0.0.1 via 192.0.2.1 dev eth0 src 192.0.2.2")) as run:
            self.assertEqual(iperf.route(TARGET), PATH)
            self.assertEqual(run.call_args.args[0], ["ip", "-4", "route", "get", TARGET])

    async def test_measure_and_nightly(self):
        cfg = {"iperf_host": TARGET, "backend": "iperf3", "interface": "wlan0", "asn": 123,
               "expected_ip": "example.org", "guard": None}
        hass = MagicMock()
        diagnostic = {}
        with (patch.object(iperf, "prepare", AsyncMock(return_value=(TARGET, "ssh", "iperf3", "key", "known", PATH))),
              patch.object(iperf, "probes", AsyncMock(return_value={"ping": 20, "jitter": 1, "loss": 0})),
              patch.object(iperf, "direction", AsyncMock(side_effect=[(262, 327500000, 1079), (320, 400000000, 906)])) as direction):
            result = await iperf.measure(hass, cfg, lambda: None, diagnostic)
            self.assertEqual((result["download"], result["upload"], result["ping"]), (320,262,20))
            self.assertEqual(result["route_interface"], "eth0")
            self.assertEqual([x.args[-1] for x in direction.await_args_list], [False, True])
        runner = object.__new__(Runner)
        runner.hass, runner.cfg = hass, cfg
        runner.lock = asyncio.Lock()
        runner.changed = False
        runner.closed = False
        runner.store = AsyncMock()
        runner.data = {"result":{"download":500},"status":"ok"}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        with patch.object(iperf, "measure", AsyncMock(return_value=result)) as measure:
            await runner.execute("night")
            measure.assert_awaited_once()
        self.assertEqual(runner.data["slot"], "night")
        with patch.object(iperf, "measure", AsyncMock(side_effect=TimeoutError)):
            await runner.execute("night2")
        self.assertEqual(runner.data["status"], "failed")
        self.assertEqual(runner.data["result"], result)
        self.assertTrue(runner.data["last_error"]["timeout"])
        self.assertIsNone(quota.blocked({"ipinfo": dt_util.utcnow().replace(year=2099).isoformat()},
                                       "iperf3", dt_util.utcnow()))

    async def test_bounded_process_timeout(self):
        with self.assertRaises(TimeoutError):
            await iperf.run(["python3", "-c", "import time; time.sleep(60)"], .03, "failure")
        with self.assertRaises(iperf.IperfError):
            await iperf.run(["python3", "-c", "print('x'*1100000)"], 3, "failure")


class KeyServer(asyncssh.SSHServer):
    def __init__(self, public_key):
        self.public_key = public_key
    def begin_auth(self, username):
        return True
    def public_key_auth_supported(self):
        return True
    def validate_public_key(self, username, key):
        return username == "root" and key == self.public_key


@skipUnless(shutil.which("ssh"), "OpenSSH client unavailable")
class SSHTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.client_key = asyncssh.generate_private_key("ssh-ed25519")
        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.key = self.path / "id_ed25519"
        self.key.write_bytes(self.client_key.export_private_key("openssh"))
        self.key.chmod(0o600)
        self.known = self.path / "known_hosts"
        self.commands = []

    async def listen(self, handler):
        self.server = await asyncssh.create_server(
            lambda: KeyServer(self.client_key.convert_to_public()), "127.0.0.1", 0,
            server_host_keys=[self.host_key], process_factory=handler)
        self.addAsyncCleanup(self.close_server)
        self.port = self.server.get_port()
        self.known.write_bytes(f"[127.0.0.1]:{self.port} ".encode() + self.host_key.export_public_key("openssh"))

    async def close_server(self):
        self.server.close()
        await self.server.wait_closed()

    def command(self, *args):
        real = iperf.ssh_args(*args)
        return [real[0], "-p", str(self.port), *real[1:]]

    async def test_authentication_and_wrong_host_key(self):
        async def handler(process):
            self.commands.append(process.command)
            if process.command == iperf.CHECK:
                process.stdout.write("iperf 3.16 (test)\n")
                process.exit(0)
            else:
                process.exit(1)
        await self.listen(handler)
        argv = self.command(shutil.which("ssh"), "127.0.0.1", self.key, self.known,
                            "127.0.0.1", iperf.CHECK)
        self.assertIn(b"iperf 3.16", await iperf.run(argv, 5, "SSH failed"))
        self.known.write_bytes(f"[127.0.0.1]:{self.port} ".encode() +
                               asyncssh.generate_private_key("ssh-ed25519").export_public_key("openssh"))
        with self.assertRaises(iperf.IperfError):
            await iperf.run(argv, 5, "SSH failed")
        self.assertEqual(self.commands, [iperf.CHECK])

    @skipUnless(shutil.which("iperf3"), "iPerf3 not installed in local test host")
    async def test_real_bidirectional_transfer(self):
        # Actual OpenSSH client, authenticated local test peer, actual iPerf3
        # binaries. Only the private-address and kernel route check are mocked.
        async def handler(process):
            self.commands.append(process.command)
            if process.command != "timeout -k 2 40 /usr/bin/iperf3 -s -B 127.0.0.1 -p 5201 -1 --forceflush":
                process.exit(1)
                return
            child = await asyncio.create_subprocess_exec(*process.command.split(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                while line := await child.stdout.readline():
                    process.stdout.write(line.decode())
                process.exit(await child.wait())
            finally:
                await iperf.stop(child)
        await self.listen(handler)
        original = iperf.ssh_args
        def add_port(*args):
            argv = original(*args)
            return [argv[0], "-p", str(self.port), *argv[1:]]
        with (patch.object(iperf, "host", return_value="127.0.0.1"),
              patch.object(iperf, "verify_route", AsyncMock(return_value=("lo", "127.0.0.1", None))),
              patch.object(iperf, "ssh_args", side_effect=add_port)):
            for reverse in (False, True):
                speed, count, retries = await iperf.direction("127.0.0.1", shutil.which("ssh"),
                    shutil.which("iperf3"), self.key, self.known, ("lo", "127.0.0.1", None), reverse)
                self.assertGreater(speed, 0)
                self.assertGreater(count, 0)
                self.assertGreaterEqual(retries, 0)
        self.assertEqual(len(self.commands), 2)
