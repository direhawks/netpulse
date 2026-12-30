"""CLI boundary, installation integrity, migration and route safety."""

import asyncio
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.netpulse import cli, engine
from custom_components.netpulse.config_flow import menu, unpack

SERVER = "https://example.org/backend"
CFG = dict(interface="eth0", asn=123, backend="librespeed", server=SERVER,
           limit=0, ping_host="1.1.1.1", name="WAN")


def report(**kw):
    return json.dumps([dict({"server": {"url": SERVER + "/"}, "download": 387.23,
                            "bytes_received": 755000000, "upload": 91.14,
                            "bytes_sent": 177710000}, **kw)]).encode()


class CLITests(IsolatedAsyncioTestCase):
    def test_strict_json(self):
        for bad in (b"", b"[]", b"{}", report(server={"url": "https://other.invalid"}),
                    report(upload=0), report(upload=float("nan")), report(bytes_sent=-1)):
            with self.assertRaises(cli.CLIError):
                cli.parse(bad, SERVER, "upload")
        self.assertEqual(cli.parse(report(), SERVER, "upload"), (91.14, 177710000))

    def test_legacy_fields(self):
        for cfg in ({}, CFG):
            schema = menu(["eth0"], cfg, {})
            fields = next(v for k, v in schema.schema.items() if k == "measurement")
            self.assertEqual({str(k) for k in fields.schema.schema}, {"server", "backend"})
        old = dict(CFG, backend="cloudflare", limit=512, profile="normal", source_ip="10.0.0.3")
        cfg = unpack(["eth0"], old, {"name": "WAN", "interface": "eth0"})
        for key in old:
            self.assertEqual(old[key], cfg[key])

    async def test_hash_and_cache(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w:gz") as archive:
            item = tarfile.TarInfo("librespeed-cli")
            item.size = 3
            archive.addfile(item, io.BytesIO(b"abc"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "librespeed-cli"
            digest = hashlib.sha256(b"abc").hexdigest()
            sha = hashlib.sha256(raw.getvalue()).hexdigest()
            for a, b in [("bad", digest), (sha, "bad")]:
                with self.assertRaises(cli.CLIError):
                    cli.install(path, raw.getvalue(), a, b)
                self.assertFalse(path.exists())
            cli.install(path, raw.getvalue(), sha, digest)
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
            with patch.dict(cli.PINS, {cli.platform.machine(): ("test", sha, digest)}):
                self.assertEqual(await cli.executable(None, tmp), path)
            path.write_bytes(b"tamper")
            self.assertFalse(cli.verify(path, digest))

    async def test_engine_uses_cli(self):
        proc = MagicMock(returncode=0, communicate=AsyncMock(return_value=(report(), b"")),
                         wait=AsyncMock())
        with (
            patch.object(engine, "session", return_value=MagicMock()),
            patch.object(engine, "verify", AsyncMock(return_value="ISP")),
            patch.object(engine, "probes", AsyncMock(return_value={})),
            patch.object(cli, "executable", AsyncMock(return_value="/cli")),
            patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)) as start,
            patch.object(engine.librespeed, "run") as legacy,
        ):
            result = await engine.measure(CFG, lambda: None)
        legacy.assert_not_called()
        self.assertEqual(start.await_count, 2)
        for call, flag in zip(start.await_args_list, ("--no-upload", "--no-download")):
            self.assertIn(flag, call.args)
            self.assertIn("--interface", call.args)
            self.assertNotIn("--share", call.args)
            self.assertNotIn("--source", call.args)
            self.assertEqual(call.kwargs["env"], {})
        self.assertEqual(result["download"], 387.23)
        self.assertEqual(result["upload"], 91.14)
        self.assertEqual(result["method"], "librespeed_cli")
        self.assertEqual(result["data_used"], 932.71)

    async def test_route_mismatch_stops_before_launch(self):
        cfg = dict(CFG, source_ip="10.0.0.3", gateway="10.0.0.1")
        with (
            patch.object(asyncio.get_running_loop(), "getaddrinfo",
                         AsyncMock(return_value=[(0,0,0,0,("192.0.2.1",443))])),
            patch.object(cli, "check_gateway", side_effect=cli.WrongPath) as check,
            patch.object(asyncio, "create_subprocess_exec") as start,
            self.assertRaises(cli.WrongPath),
        ):
            await cli.run("/cli", cfg, SERVER, "download", lambda: None, {})
        start.assert_not_called()
        check.assert_called_once_with("eth0", "192.0.2.1", "10.0.0.3", "10.0.0.1", force_interface=False)

    async def test_cancel_reaps_bound_process(self):
        done = asyncio.Event()
        async def communicate(data):
            await done.wait()
            return b"", b""
        proc = MagicMock(returncode=None, communicate=communicate, wait=AsyncMock())
        proc.kill.side_effect = done.set
        with (
            patch.object(cli, "validate_path", AsyncMock()),
            patch.object(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)) as start,
        ):
            task = asyncio.create_task(cli.run("/cli", dict(CFG, source_ip="10.0.0.3"),
                                               SERVER, "upload", lambda: None, {}))
            await asyncio.sleep(.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        self.assertIn("--source", start.await_args.args)
        self.assertNotIn("--interface", start.await_args.args)
        proc.kill.assert_called_once()
        proc.wait.assert_awaited_once()
