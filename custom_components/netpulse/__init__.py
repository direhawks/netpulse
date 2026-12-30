"""NetPulse connection lifecycle."""

import asyncio
import logging
import socket
from datetime import time
from pathlib import Path

import aiohttp
from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from . import asus, cli, librespeed, quota
from .engine import WrongProvider, measure
from .routing import WrongPath, path_identity

DOMAIN = "netpulse"
PLATFORMS = ["sensor", "button"]
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass, config):
    """Serve the bundled dashboard module once per HA process."""
    version = (await async_get_integration(hass, DOMAIN)).version
    url = f"/netpulse/netpulse-card-{version}.js"
    path = Path(__file__).with_name("netpulse-card.js")
    await hass.http.async_register_static_paths(
        [StaticPathConfig(url, str(path), False)]
    )
    frontend.add_extra_js_url(hass, url)
    return True


def slots(cfg):
    start = time.fromisoformat(cfg["start"])
    return (
        [(start.hour + i) % 24 for i in range(0, 24, int(cfg["hours"]))],
        start.minute,
        start.second,
    )


def identity(cfg):
    return [
        cfg.get(k) for k in ("interface", "asn", "guard", "required_state", "ping_host")
    ] + path_identity(cfg)


def failure_reason(exc):
    """Never expose arbitrary exception text, URLs, headers or credentials."""
    if isinstance(exc, RuntimeError) and str(exc) == "ASUS speed test unavailable":
        return str(exc)
    if isinstance(exc, cli.CLIError):
        return str(exc)
    if isinstance(exc, aiohttp.ClientResponseError):
        if exc.status == 429:
            return "HTTP 429 · Too many requests"
        return f"HTTP {exc.status}"
    if isinstance(exc, TimeoutError):
        return "Timeout"
    if isinstance(exc, (socket.gaierror, aiohttp.ClientConnectorDNSError)):
        return "DNS lookup failed"
    if isinstance(exc, aiohttp.ClientSSLError):
        return "TLS connection failed"
    if isinstance(exc, OSError) and exc.errno:
        return f"{type(exc).__name__} (errno {exc.errno})"
    if isinstance(exc, ValueError) and str(exc) in {
        "Incomplete transfer", "Incomplete download", "Unexpected payload",
        "No data", "Invalid network identity", "Missing server timing", "No LibreSpeed server available",
    }:
        return str(exc)
    return type(exc).__name__


class Runner(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry)
        self.cfg = entry.options
        self.store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.lock = hass.data.setdefault(DOMAIN, asyncio.Lock())
        self.task = None
        self.closed = False
        self.changed = False

    async def start(self):
        saved = await self.store.async_load() or {}
        if saved.get("identity") != identity(self.cfg):
            saved = {"identity": identity(self.cfg), "status": "idle", "limits": saved.get("limits", {})}
            await self.store.async_save(saved)
        saved.pop("learning", None)
        self.async_set_updated_data(saved)
        if self.cfg["enabled"]:
            hours, minute, second = slots(self.cfg)
            self.config_entry.async_on_unload(
                async_track_time_change(
                    self.hass, self.schedule, hour=hours, minute=minute, second=second
                )
            )

    async def schedule(self, now):
        stamp = now.strftime("%Y-%m-%d %H:%M")
        if self.data.get("slot") != stamp:
            await self.run(stamp)

    def guard(self):
        if self.changed or (
            self.cfg.get("guard")
            and not self.hass.states.is_state(
                self.cfg["guard"], self.cfg["required_state"]
            )
        ):
            raise WrongProvider

    @callback
    def track(self, event):
        state = event.data.get("new_state")
        if not state or state.state != self.cfg["required_state"]:
            self.changed = True

    async def run(self, stamp=None):
        if self.task or self.closed:
            return
        self.task = self.config_entry.async_create_task(
            self.hass, self.execute(stamp), "NetPulse speed test"
        )
        try:
            await self.task
        finally:
            self.task = None

    async def reset_learning(self):
        async with self.lock:
            if self.closed:
                return
            record = dict(self.data)
            record.pop("preferred_server", None)
            await self.store.async_save(record)
            self.async_set_updated_data(record)

    async def execute(self, stamp):
        self.async_set_updated_data(dict(self.data, status="queued"))
        async with self.lock:
            record = dict(self.data)
            if stamp:
                record["slot"] = stamp
            limits = record["limits"] = dict(record.get("limits", {}))
            service = quota.blocked(limits, self.cfg.get("backend", "cloudflare"), dt_util.utcnow())
            if service:
                record.update(status="skipped", skip_reason="HTTP 429 · Cooldown",
                              retry_at=limits[service], limited_service=service,
                              attempt=dt_util.utcnow().isoformat())
                await self.store.async_save(record)
                self.async_set_updated_data(record)
                return
            record.pop("retry_at", None)
            record.pop("limited_service", None)
            preferred = record.get("preferred_server")
            self.changed = False
            self.async_set_updated_data(dict(record, status="testing"))
            diagnostic = {
                "stage": "guard",
                "limits": limits,
                "interface": self.cfg["interface"],
                "expected_asn": self.cfg["asn"],
                "backend": self.cfg.get("backend", "cloudflare"),
            }
            remove = None
            try:
                if self.cfg.get("guard"):
                    remove = async_track_state_change_event(
                        self.hass, [self.cfg["guard"]], self.track
                    )
                if diagnostic["backend"] == asus.BACKEND:
                    result = await asus.measure(self.hass, self.cfg, self.guard, diagnostic)
                else:
                    result = await measure(self.cfg, self.guard, diagnostic, preferred,
                                           cache=self.hass.config.path(".netpulse"))
            except WrongPath as exc:
                record["status"] = "skipped"
                record["skip_reason"] = str(exc)
            except WrongProvider:
                record["status"] = "skipped"
                record["skip_reason"] = (
                    "Provider mismatch" if diagnostic.get("detected_asn") not in
                    (None, self.cfg["asn"]) else "Guard condition not met"
                )
            except Exception as exc:
                record.pop("preferred_server", None)
                record["status"] = "failed"
                diagnostic.update(
                    reason=failure_reason(exc),
                    failed_at=dt_util.utcnow().isoformat(),
                    http_status=getattr(exc, "status", None),
                    timeout=isinstance(exc, TimeoutError),
                )
                diagnostic.pop("limits", None)
                service = ("ipinfo" if diagnostic["stage"].startswith("provider") else
                           getattr(exc, "netpulse_service", None) or
                           diagnostic.get("test_backend", diagnostic["backend"]))
                until = quota.remember(limits, service, exc, dt_util.utcnow())
                if until:
                    diagnostic.update(retry_at=until, limited_service=service)
                    record.update(retry_at=until, limited_service=service)
                record["last_error"] = diagnostic
                record["error_active"] = True
                _LOGGER.warning("Test failed on %s during %s (%s)",
                                diagnostic["interface"], diagnostic["stage"],
                                diagnostic["reason"])
            else:
                if (self.cfg.get("backend") == "librespeed" and not self.cfg.get("server")
                        and result.get("test_server") in librespeed.PUBLIC):
                    record["preferred_server"] = result["test_server"]
                record.update(
                    status="ok", error_active=False, result=result,
                    when=result.get("router_test_time") or dt_util.utcnow().isoformat()
                )
            finally:
                if remove:
                    remove()
            if record["status"] != "skipped":
                record.pop("skip_reason", None)
            record["attempt"] = dt_util.utcnow().isoformat()
            await self.store.async_save(record)
            self.async_set_updated_data(record)
        if self.cfg.get("notify") and record["status"] == "ok":
            await self.hass.services.async_call(
                "script",
                "turn_on",
                {
                    "entity_id": self.cfg["notify"],
                    "variables": {
                        "title": f"NetPulse · {self.cfg['name']}",
                        "message": speeds(result),
                    },
                },
            )


def speeds(result):
    return f"↓ {result['download']:g}  ↑ {result['upload']:g} Mbit/s"


async def async_setup_entry(hass, entry):
    runner = entry.runtime_data = Runner(hass, entry)
    await runner.start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    runner = entry.runtime_data
    runner.closed = True
    if runner.task:
        runner.task.cancel()
        await asyncio.gather(runner.task, return_exceptions=True)
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    runner.closed = ok
    return ok


async def async_remove_entry(hass, entry):
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_remove()
