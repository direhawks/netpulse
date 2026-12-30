"""Read the ASUS router's own speed test without making internet probes."""

import asyncio
import math
from time import monotonic

from homeassistant.util import dt as dt_util

from .routing import WrongPath

BACKEND = "asus"
BUTTON = "button.speed_test_run"
LAST_TEST = "sensor.speed_test_last_test"
METRICS = {
    "download": "sensor.speed_test_download",
    "upload": "sensor.speed_test_upload",
    "ping": "sensor.speed_test_latency",
}
ENTITIES = (BUTTON, LAST_TEST, *METRICS.values())
TIMEOUT = 180
INTERVAL = 1
SETTLE = 3


def discovered(hass):
    """Offer the method only when all five state entities exist."""
    return all(hass.states.get(entity) is not None for entity in ENTITIES)


def test_time(state):
    if state is None:
        return None
    try:
        value = dt_util.parse_datetime(state.state)
        return dt_util.as_utc(value) if value is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def value(state, key):
    if state is None:
        return None
    # Match the units exposed by ASUSWRT, including HA unit conversions.
    unit = state.attributes.get("unit_of_measurement")
    factors = (
        {"ms": 1, "s": 1000, "µs": .001, None: 1} if key == "ping"
        else {"Mbit/s": 1, "Mbps": 1, "kbit/s": .001, "Kbit/s": .001,
              "Gbit/s": 1000, "bit/s": .000001, None: 1}
    )
    try:
        number = float(state.state) * factors[unit]
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def snapshot(hass, stamp):
    """The router's last-test timestamp is the authoritative completion marker.

    Some ASUS entities are not re-reported when the value is unchanged.
    Do not require per-sensor last_reported timestamps to advance.
    """
    readings = {key: value(hass.states.get(entity), key) for key, entity in METRICS.items()}
    if any(number is None for number in readings.values()):
        return None
    return dict(
        readings, jitter=None, loss=None, data_used=None, duration=None,
        method=BACKEND, test_server="Asus Speed Test",
        probe_method=BACKEND, router_test_time=stamp.isoformat(),
    )


async def collect(hass, guard, baseline=None, earliest=None):
    """Wait for a new completion marker and a stable, valid sensor snapshot.

    Only used during a requested or newly observed test, never polling at idle.
    """
    previous = None
    stable_since = None
    while True:
        guard()
        stamp = test_time(hass.states.get(LAST_TEST))
        result = None
        if (stamp is not None and (baseline is None or stamp > baseline)
                and (earliest is None or stamp >= earliest)):
            result = snapshot(hass, stamp)
        if result is None or result != previous:
            previous = result
            stable_since = monotonic()
        if result is not None and monotonic() - stable_since >= SETTLE:
            guard()
            return result
        await asyncio.sleep(INTERVAL)


def validate_path(cfg):
    if any(cfg.get(k) for k in ("source_ip", "gateway", "expected_ip")):
        raise WrongPath("Asus Speed Test cannot verify a custom network path")


async def measure(hass, cfg, guard, diagnostic):
    diagnostic.update(stage="asus_availability", test_backend=BACKEND)
    guard()
    # ASUS controls the active router WAN, not an arbitrary HA host route.
    validate_path(cfg)
    if not discovered(hass) or hass.states.get(BUTTON).state == "unavailable":
        raise RuntimeError("ASUS speed test unavailable")
    baseline = test_time(hass.states.get(LAST_TEST))
    started = dt_util.utcnow()
    clock = monotonic()
    diagnostic["stage"] = "asus_trigger"
    async with asyncio.timeout(TIMEOUT):
        await hass.services.async_call("button", "press", {"entity_id": BUTTON}, blocking=True)
        diagnostic["stage"] = "asus_result"
        while True:
            guard()
            stamp = test_time(hass.states.get(LAST_TEST))
            # Require a newer router result, not a restored/old result or a
            # mere state update. Router timestamps may have second precision.
            if (stamp is not None and (baseline is None or stamp > baseline)
                    and stamp >= started.replace(microsecond=0)):
                states = {key: hass.states.get(entity) for key, entity in METRICS.items()}
                readings = {key: value(state, key) for key, state in states.items()}
                if all(
                    readings[key] is not None and state.last_reported >= started
                    for key, state in states.items()
                ):
                    guard()
                    return dict(
                        readings, jitter=None, loss=None, data_used=None,
                        duration=round(monotonic() - clock, 2),
                        method=BACKEND, test_server="Asus Speed Test",
                        probe_method=BACKEND, router_test_time=stamp.isoformat(),
                    )
            await asyncio.sleep(INTERVAL)
