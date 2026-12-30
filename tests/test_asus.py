from datetime import timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.util import dt as dt_util

from custom_components.netpulse import Runner, asus, engine, identity, quota
from custom_components.netpulse.config_flow import form
from custom_components.netpulse.routing import WrongPath


class AsusTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = dt_util.utcnow()
        self.before = self.now - timedelta(minutes=5)
        self.hass = MagicMock()
        self.states = {}
        self.hass.states.get.side_effect = self.states.get
        self.hass.services.async_call = AsyncMock()
        self.cfg = form(["eth0"], {})({"name": "Fiber", "asn": 123})
        self.set_states(self.before, self.before)

    def set_states(self, marker, reported, download="941.0", upload="936.7", ping="3.8"):
        self.states[asus.BUTTON] = SimpleNamespace(state="unknown")
        self.states[asus.LAST_TEST] = SimpleNamespace(state=marker.isoformat())
        for key, raw in (("download", download), ("upload", upload), ("ping", ping)):
            self.states[asus.METRICS[key]] = SimpleNamespace(
                state=raw, last_reported=reported,
                attributes={"unit_of_measurement": "ms" if key == "ping" else "Mbit/s"},
            )

    async def test_result_and_same_values(self):
        async def press(*args, **kwargs):
            self.set_states(self.now + timedelta(seconds=1), self.now + timedelta(seconds=1))
        self.hass.services.async_call.side_effect = press
        result = await asus.measure(self.hass, self.cfg, lambda: None, {})
        self.hass.services.async_call.assert_awaited_once_with(
            "button", "press", {"entity_id": asus.BUTTON}, blocking=True
        )
        self.assertEqual((result["download"], result["upload"], result["ping"]), (941, 936.7, 3.8))
        self.assertIsNone(result["loss"])
        self.assertIsNone(result["jitter"])
        self.assertIsNone(result["data_used"])
        self.assertEqual(result["router_test_time"], (self.now + timedelta(seconds=1)).isoformat())

    async def test_stale_and_partial_results(self):
        for mode in ("stale", "partial", "invalid"):
            self.set_states(self.before, self.before)
            async def press(*args, **kwargs):
                marker = self.before if mode == "stale" else self.now + timedelta(seconds=1)
                reported = self.before if mode == "partial" else self.now + timedelta(seconds=1)
                self.set_states(marker, reported, download="NaN" if mode == "invalid" else "941")
            self.hass.services.async_call.side_effect = press
            with patch.object(asus, "TIMEOUT", .01), patch.object(asus, "INTERVAL", .001):
                with self.assertRaises(TimeoutError):
                    await asus.measure(self.hass, self.cfg, lambda: None, {})

    async def test_missing_and_custom_route(self):
        self.states.pop(asus.METRICS["ping"])
        self.assertFalse(asus.discovered(self.hass))
        with self.assertRaises(RuntimeError):
            await asus.measure(self.hass, self.cfg, lambda: None, {})
        with self.assertRaises(WrongPath):
            await asus.measure(self.hass, dict(self.cfg, gateway="192.0.2.1"), lambda: None, {})
        self.hass.services.async_call.assert_not_awaited()

    async def test_guard_after_trigger(self):
        guard = MagicMock(side_effect=[None, engine.WrongProvider()])
        with self.assertRaises(engine.WrongProvider):
            await asus.measure(self.hass, self.cfg, guard, {})

    async def test_runner_preserves_results_and_skips_ipinfo(self):
        import asyncio
        runner = object.__new__(Runner)
        runner.hass = self.hass
        runner.cfg = dict(self.cfg, backend="asus")
        runner.lock = asyncio.Lock()
        runner.store = AsyncMock()
        runner.data = {"identity": identity(self.cfg), "status": "ok",
                       "result": {"download": 500}, "when": self.before.isoformat(),
                       "limits": {"ipinfo": (self.now + timedelta(hours=1)).isoformat()}}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        self.assertEqual(identity(runner.cfg), identity(self.cfg))
        self.assertIsNone(quota.blocked(runner.data["limits"], "asus", self.now))
        with patch("custom_components.netpulse.measure", AsyncMock()) as internet:
            with patch.object(asus, "measure", AsyncMock(side_effect=TimeoutError)):
                await runner.execute(None)
            self.assertEqual(runner.data["status"], "failed")
            self.assertEqual(runner.data["result"]["download"], 500)
            expected = {"download": 941, "upload": 936.7, "ping": 3.8,
                        "router_test_time": self.now.isoformat()}
            with patch.object(asus, "measure", AsyncMock(return_value=expected)):
                await runner.execute(None)
            self.assertEqual(runner.data["status"], "ok")
            self.assertEqual(runner.data["result"], expected)
            self.assertEqual(runner.data["when"], self.now.isoformat())
            internet.assert_not_awaited()


    async def test_external_import_unchanged_metrics_and_deduplication(self):
        import asyncio
        runner = object.__new__(Runner)
        runner.hass = self.hass
        runner.cfg = dict(self.cfg, backend="asus", guard="sensor.wan", required_state="active")
        runner.closed = False
        runner.lock = asyncio.Lock()
        runner.store = AsyncMock()
        runner.data = {"status": "ok", "when": self.before.isoformat(),
                       "result": {"download": 500}, "slot": "night"}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        self.states["sensor.wan"] = SimpleNamespace(state="active", last_changed=self.before)
        # Router has confirmed a new test, although readings are unchanged
        # and the integration did not report them again.
        stamp = self.now
        self.set_states(stamp, self.before)
        began = stamp - timedelta(seconds=asus.TIMEOUT)
        with patch.object(asus, "SETTLE", 0):
            await runner.import_asus(stamp, began)
            await runner.import_asus(stamp, began)
        self.assertEqual(runner.data["result"]["download"], 941)
        self.assertEqual(runner.data["when"], stamp.isoformat())
        self.assertEqual(runner.data["slot"], "night")
        runner.store.async_save.assert_awaited_once()
        self.hass.services.async_call.assert_not_awaited()

    async def test_external_import_checks_wan(self):
        import asyncio
        runner = object.__new__(Runner)
        runner.hass = self.hass
        runner.cfg = dict(self.cfg, backend="asus", guard="sensor.wan", required_state="active")
        runner.closed = False
        runner.lock = asyncio.Lock()
        runner.store = AsyncMock()
        runner.data = {"status": "ok", "when": self.before.isoformat(), "result": {"download": 500}}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        self.set_states(self.now, self.now)
        began = self.now - timedelta(seconds=asus.TIMEOUT)
        for state in (
            SimpleNamespace(state="standby", last_changed=self.before),
            SimpleNamespace(state="active", last_changed=self.now),
        ):
            self.states["sensor.wan"] = state
            with patch.object(asus, "SETTLE", 0):
                await runner.import_asus(self.now, began)
        runner.cfg.pop("guard")
        self.hass.config_entries.async_entries.return_value = [object(), object()]
        with patch.object(asus, "SETTLE", 0):
            await runner.import_asus(self.now, began)
        runner.store.async_save.assert_not_awaited()
        self.assertEqual(runner.data["result"]["download"], 500)
        self.hass.services.async_call.assert_not_awaited()
