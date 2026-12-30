"""Router-native speed tests using the Starlink local Device/Handle RPC.

Minimal protobuf schema from the reflected Device API (start=1027,
status=1028). Unknown firmware fields are ignored. No cloud API or route writes.
"""
import asyncio
import math
from statistics import fmean
from time import monotonic

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from homeassistant.helpers import entity_registry
from homeassistant.util import dt as dt_util

from .routing import check_gateway

BACKEND = "starlink"
HOST = "192.168.1.1"
PORT = 9000
TIMEOUT = 180
INTERVAL = 2
POLL = 30
RPC_TIMEOUT = 4
RPC = "/SpaceX.API.Device.Device/Handle"


def schema():
    # Build only the fields needed by this integration; no generated runtime
    # downloads or reflection calls at every poll.
    file = descriptor_pb2.FileDescriptorProto(name="netpulse_starlink.proto", syntax="proto3",
                                              package="netpulse.starlink")
    F = descriptor_pb2.FieldDescriptorProto
    def msg(name, fields):
        m = file.message_type.add(name=name)
        for key, number, typ, repeated, target in fields:
            f = m.field.add(name=key, number=number, type=typ,
                            label=F.LABEL_REPEATED if repeated else F.LABEL_OPTIONAL)
            if target:
                f.type_name = ".netpulse.starlink." + target
    scalar = lambda key, number, typ, repeated=False: (key, number, typ, repeated, None)
    nested = lambda key, number, target: (key, number, F.TYPE_MESSAGE, False, target)
    msg("Empty", [])
    msg("Direction", [scalar("throughputs_mbps", 1, F.TYPE_FLOAT, True),
                      scalar("err", 2, F.TYPE_INT32)])
    msg("SpeedtestStatus", [scalar("running", 1, F.TYPE_BOOL), scalar("id", 2, F.TYPE_UINT32),
                            nested("up", 1000, "Direction"), nested("down", 1001, "Direction")])
    msg("GetSpeedtestStatusResponse", [nested("status", 1, "SpeedtestStatus")])
    msg("DeviceStatus", [scalar("code", 1, F.TYPE_INT32)])
    msg("Request", [nested("start_speedtest", 1027, "Empty"),
                    nested("get_speedtest_status", 1028, "Empty")])
    msg("Response", [nested("status", 2, "DeviceStatus"),
                     nested("start_speedtest", 1027, "Empty"),
                     nested("get_speedtest_status", 1028, "GetSpeedtestStatusResponse")])
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return tuple(message_factory.GetMessageClass(pool.FindMessageTypeByName("netpulse.starlink." + x))
                 for x in ("Request", "Response"))


Request, Response = schema()


class StarlinkError(RuntimeError):
    """Fixed diagnostic message, without raw response content."""


async def call(cfg, method):
    # gRPC follows the normal kernel route. Check the actual route rather
    # than forcing an interface (which could conceal a wrong default route).
    await asyncio.to_thread(check_gateway, cfg["interface"], HOST, None, None,
                            force_interface=False)
    request = Request()
    getattr(request, method).SetInParent()
    try:
        async with grpc.aio.insecure_channel(
            f"{HOST}:{PORT}", options=(("grpc.enable_http_proxy", 0),
                                       ("grpc.max_receive_message_length", 65536),
                                       ("grpc.enable_retries", 0))
        ) as channel:
            rpc = channel.unary_unary(RPC, request_serializer=Request.SerializeToString,
                                      response_deserializer=Response.FromString)
            response = await rpc(request, timeout=RPC_TIMEOUT)
    except grpc.aio.AioRpcError as exc:
        if exc.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
            raise TimeoutError from exc
        raise StarlinkError("Starlink API unavailable") from exc
    if response.status.code or not response.HasField(method):
        raise StarlinkError("Starlink API rejected request")
    return getattr(response, method)


async def status(cfg):
    response = await call(cfg, "get_speedtest_status")
    if not response.HasField("status"):
        raise StarlinkError("Missing Starlink status")
    return response.status


def latency(hass):
    """Use only the official Starlink integration's fresh, unique PoP ping."""
    registry = entity_registry.async_get(hass)
    entries = [e for e in registry.entities.values()
               if e.platform == "starlink" and e.domain == "sensor"
               and e.translation_key == "ping" and not e.disabled]
    if len(entries) != 1:
        return None
    state = hass.states.get(entries[0].entity_id)
    if state is None or (dt_util.utcnow() - state.last_reported).total_seconds() > 120:
        return None
    try:
        value = float(state.state)
        unit = state.attributes.get("unit_of_measurement")
        value *= {"ms": 1, "s": 1000}[unit]
    except (ValueError, KeyError, TypeError):
        return None
    return round(value, 2) if math.isfinite(value) and value > 0 else None


def result(hass, current, duration=None):
    if current.running or not current.id:
        raise StarlinkError("Incomplete Starlink test")
    data = {}
    for key, direction in (("download", current.down), ("upload", current.up)):
        values = list(direction.throughputs_mbps)
        if direction.err or not 3 <= len(values) <= 2048 or any(
            not math.isfinite(v) or v < 0 for v in values
        ):
            raise StarlinkError("Incomplete Starlink test")
        data[key] = round(fmean(values), 2)
        data[key + "_intervals_mbps"] = values
    ping = latency(hass)
    return dict(data, ping=ping, jitter=None, loss=None, data_used=None,
                duration=duration, method=BACKEND, test_server="Starlink Speed Test",
                probe_method="starlink_pop" if ping is not None else "unavailable",
                aggregation="mean_of_router_samples", router_test_id=current.id)


async def measure(hass, cfg, diagnostic):
    diagnostic.update(stage="starlink_status", test_backend=BACKEND)
    started = monotonic()
    async with asyncio.timeout(TIMEOUT):
        baseline = await status(cfg)
        # Reuse an already running test, never start a second concurrent test.
        if not baseline.running:
            diagnostic["stage"] = "starlink_trigger"
            await call(cfg, "start_speedtest")
        diagnostic["stage"] = "starlink_result"
        while True:
            current = await status(cfg)
            if current.id and not current.running and (baseline.running or current.id != baseline.id):
                return result(hass, current, round(monotonic() - started, 2))
            await asyncio.sleep(INTERVAL)
