import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.netpulse import Runner, engine, identity, slots
from custom_components.netpulse.button import RunTest
from custom_components.netpulse.config_flow import form
from custom_components.netpulse.sensor import Reading


class Tests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = form(["eth0"], {})({"name": "Example", "asn": 123})
        self.result = {
            "download": 123.1,
            "upload": 50,
            "ping": 5.1,
            "loss": 0,
            "jitter": 2,
            "provider": "Example",
        }

    def test_schedule(self):
        self.assertEqual(slots(self.cfg), ([3], 0, 0))
        self.assertEqual(
            slots(dict(self.cfg, start="21:15:00", hours="6")), ([21, 3, 9, 15], 15, 0)
        )
        self.assertEqual(identity(self.cfg), identity(dict(self.cfg, hours="12")))
        self.assertNotEqual(
            identity(self.cfg), identity(dict(self.cfg, interface="wifi"))
        )

    async def test_mismatch(self):
        with (
            patch.object(engine, "provider", AsyncMock(return_value=(123, "Example"))),
            self.assertRaises(engine.WrongProvider),
        ):
            await engine.verify(None, 456)

    async def test_binding(self):
        with patch.object(engine.socket, "socket") as sock:
            sock.return_value.setsockopt.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                engine.bound_socket("wlan0", (2, 1, 6))
            sock.return_value.close.assert_called_once()

    async def test_limit(self):
        with patch.object(engine, "transfer", AsyncMock()) as transfer:
            self.assertGreater(await engine.throughput(None, False, 5), 0)
            self.assertEqual(
                sum(call.args[2] for call in transfer.call_args_list), 5000000
            )

    async def test_run(self):
        runner = object.__new__(Runner)
        runner.hass = MagicMock()
        runner.cfg = self.cfg
        runner.config_entry = MagicMock()
        runner.config_entry.async_create_task.side_effect = lambda h, c, n: (
            asyncio.create_task(c)
        )
        runner.lock = asyncio.Lock()
        runner.store = AsyncMock()
        runner.task = None
        runner.closed = False
        runner.data = {}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        with patch(
            "custom_components.netpulse.measure", AsyncMock(return_value=self.result)
        ) as test:
            await asyncio.gather(RunTest(runner, "run").async_press(), runner.run())
            self.assertEqual(test.await_count, 1)
            self.assertEqual(
                Reading(runner, "summary").native_value, "↓ 123.1  ↑ 50 Mbit/s"
            )
            test.side_effect = OSError()
            await runner.run()
            self.assertEqual(runner.data["status"], "failed")
            self.assertEqual(Reading(runner, "download").native_value, 123.1)
            test.side_effect = engine.WrongProvider()
            await runner.run()
            self.assertEqual(runner.data["status"], "skipped")
            self.assertIn("⚠", Reading(runner, "details").native_value)
            test.side_effect = engine.WrongPath("Public IP mismatch")
            await runner.run()
            self.assertEqual(runner.data["status"], "skipped")
            self.assertEqual(runner.data["skip_reason"], "Public IP mismatch")
            self.assertEqual(Reading(runner, "download").native_value, 123.1)
            test.side_effect = TimeoutError("private URL")
            await runner.run()
            error = Reading(runner, "last_error")
            self.assertTrue(error.extra_state_attributes["timeout"])
            self.assertNotIn("private URL", str(runner.data))
            self.assertEqual(Reading(runner, "details").extra_state_attributes["reason"], "Timeout")
            test.side_effect = None
            await runner.run()
            self.assertEqual(error.native_value, "OK")
            self.assertEqual(error.extra_state_attributes["reason"], "Timeout")
            self.assertNotIn("reason", Reading(runner, "status").extra_state_attributes)
