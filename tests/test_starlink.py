import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

import grpc
from homeassistant.util import dt as dt_util

from custom_components.netpulse import Runner, starlink, quota
from custom_components.netpulse.config_flow import form
from custom_components.netpulse.routing import WrongPath


def status(test_id, running=False, up=(10, 20, 30), down=(60, 90, 120), err=0):
    response = starlink.Response()
    current = response.get_speedtest_status.status
    current.id = test_id
    current.running = running
    current.up.throughputs_mbps.extend(up)
    current.down.throughputs_mbps.extend(down)
    current.up.err = err
    return current


class TestStarlink(IsolatedAsyncioTestCase):
    def setUp(self):
        self.hass = MagicMock()
        self.cfg = form(["wlan0"], {})({"name": "Satellite", "asn": 14593, "backend": "starlink"})

    async def test_real_grpc_transport(self):
        calls = []
        async def handler(raw, context):
            calls.append(raw)
            response = starlink.Response()
            if raw == b"\x9a\x40\x00":
                response.start_speedtest.SetInParent()
            elif raw == b"\xa2\x40\x00":
                response.get_speedtest_status.status.CopyFrom(status(123))
            else:
                await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "unknown request")
            return response.SerializeToString()
        server = grpc.aio.server()
        server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
            "SpaceX.API.Device.Device", {"Handle": grpc.unary_unary_rpc_method_handler(handler)}
        ),))
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        try:
            with (patch.object(starlink, "HOST", "127.0.0.1"),
                  patch.object(starlink, "PORT", port),
                  patch.object(starlink, "check_gateway") as route):
                await starlink.call(self.cfg, "start_speedtest")
                self.assertEqual((await starlink.status(self.cfg)).id, 123)
                route.assert_called_with("wlan0", "127.0.0.1", None, None, force_interface=False)
            self.assertEqual(calls, [b"\x9a\x40\x00", b"\xa2\x40\x00"])
        finally:
            await server.stop(0)

    async def test_measure_new_and_existing(self):
        with (patch.object(starlink, "status", AsyncMock(side_effect=[
                    status(1), status(1), status(2, True), status(2)])),
              patch.object(starlink, "call", AsyncMock()) as call,
              patch.object(starlink, "INTERVAL", 0), patch.object(starlink, "latency", return_value=32)):
            result = await starlink.measure(self.hass, self.cfg, {})
            call.assert_awaited_once_with(self.cfg, "start_speedtest")
            self.assertEqual((result["download"], result["upload"], result["ping"]), (90, 20, 32))
            self.assertEqual(result["router_test_id"], 2)
        with (patch.object(starlink, "status", AsyncMock(side_effect=[status(3, True), status(3)])),
              patch.object(starlink, "call", AsyncMock()) as call,
              patch.object(starlink, "latency", return_value=None)):
            result = await starlink.measure(self.hass, self.cfg, {})
            self.assertEqual(result["router_test_id"], 3)
            call.assert_not_awaited()

    async def test_timeout_and_bad_results(self):
        with (patch.object(starlink, "status", AsyncMock(return_value=status(1))),
              patch.object(starlink, "call", AsyncMock()),
              patch.object(starlink, "TIMEOUT", .01), patch.object(starlink, "INTERVAL", .001)):
            with self.assertRaises(TimeoutError):
                await starlink.measure(self.hass, self.cfg, {})
        for bad in (status(1, True), status(1, up=(1,)), status(1, err=1),
                    status(1, down=(1, float("nan"), 3)), status(0)):
            with self.assertRaises(starlink.StarlinkError):
                starlink.result(self.hass, bad)
        with patch.object(starlink, "check_gateway", side_effect=WrongPath):
            with self.assertRaises(WrongPath):
                await starlink.status(self.cfg)

    def test_latency_source(self):
        entry = SimpleNamespace(platform="starlink", domain="sensor", translation_key="ping",
                                disabled=False, entity_id="sensor.satellite_ping")
        state = SimpleNamespace(state="32.4", attributes={"unit_of_measurement": "ms"},
                                last_reported=dt_util.utcnow())
        self.hass.states.get.return_value = state
        registry = SimpleNamespace(entities={"ping": entry})
        with patch.object(starlink.entity_registry, "async_get", return_value=registry):
            self.assertEqual(starlink.latency(self.hass), 32.4)
            state.last_reported -= timedelta(minutes=5)
            self.assertIsNone(starlink.latency(self.hass))

    async def test_external_and_schedule_standby(self):
        runner = object.__new__(Runner)
        runner.hass = self.hass
        runner.cfg = dict(self.cfg, guard="sensor.wan", required_state="active")
        self.hass.states.is_state.return_value = False
        runner.closed = False
        runner.task = None
        runner.starlink_seen = None
        runner.starlink_running = None
        runner.lock = asyncio.Lock()
        runner.store = AsyncMock()
        runner.data = {"status": "ok", "result": {"download": 500}, "slot": "old"}
        runner.async_set_updated_data = lambda data: setattr(runner, "data", data)
        with (patch.object(starlink, "status", AsyncMock(side_effect=[
                status(1), status(2, True), status(2), status(2)])),
              patch.object(starlink, "latency", return_value=32),
              patch.object(starlink, "call", AsyncMock()) as call):
            for _ in range(4):
                await runner.import_starlink()
            runner.store.async_save.assert_awaited_once()
            self.assertEqual(runner.data["result"]["router_test_id"], 2)
            self.assertEqual(runner.data["slot"], "old")
            call.assert_not_awaited()
        measured = dict(runner.data["result"], router_test_id=3)
        with patch.object(starlink, "measure", AsyncMock(return_value=measured)) as measure:
            await runner.execute("night")
            measure.assert_awaited_once()
        self.assertEqual(runner.data["slot"], "night")
        self.assertEqual(runner.data["result"]["router_test_id"], 3)
        self.assertIsNone(quota.blocked({"ipinfo": (dt_util.utcnow()+timedelta(hours=1)).isoformat()},
                                       "starlink", dt_util.utcnow()))
