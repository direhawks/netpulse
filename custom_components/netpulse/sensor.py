from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.util import dt as dt_util

from . import learning, speeds
from .engine import stream_modes
from .entity import NetEntity

UNITS = {
    "download": "Mbit/s",
    "upload": "Mbit/s",
    "ping": "ms",
    "jitter": "ms",
    "loss": "%",
    "duration": "s",
    "data_used": "MB",
}
KEYS = [*UNITS, "summary", "details", "last_test", "status", "provider", "last_error",
        "download_streams", "upload_streams"]


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([Reading(entry.runtime_data, k) for k in KEYS])


class Reading(NetEntity, SensorEntity):
    _attr_icon = "mdi:speedometer"

    def __init__(self, runner, key):
        super().__init__(runner, key)
        self.key = key
        if key == "last_error":
            self._attr_icon = "mdi:alert-circle-outline"
        if key.endswith("_streams"):
            self._attr_icon = "mdi:lan-connect"
        if key in UNITS:
            self._attr_native_unit_of_measurement = UNITS[key]
            self._attr_state_class = SensorStateClass.MEASUREMENT
        if key == "last_test":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if key == "status":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = [
                "idle",
                "queued",
                "testing",
                "ok",
                "failed",
                "skipped",
            ]

    @property
    def native_value(self):
        data = self.coordinator.data
        result = data.get("result")
        if self.key == "status":
            return data["status"]
        if self.key == "last_error":
            if not data.get("error_active", data["status"] == "failed"):
                return "OK" if data.get("when") else None
            error = data.get("last_error")
            if error and error.get("http_status") == 429 and data.get("retry_at"):
                local = dt_util.as_local(datetime.fromisoformat(data["retry_at"]))
                da = self.coordinator.hass.config.language == "da"
                message = "For mange forespørgsler · prøv fra" if da else "Too many requests · retry from"
                return f"HTTP 429 · {message} {local:%d/%m %H:%M:%S}"
            return f"{error['stage']} · {error['reason']}" if error else None
        if not result:
            return None
        when = datetime.fromisoformat(data["when"])
        if self.key == "last_test":
            return when
        if self.key == "summary":
            return speeds(result)
        if self.key == "details":
            ping = result["ping"]
            latency = f"{ping:.0f} ms" if ping is not None else "— ms"
            degraded = result.get("download_degraded") or result.get("upload_degraded")
            mark = "⚠ " if degraded or data["status"] in ("failed", "skipped") else ""
            return f"{mark}{latency} · {dt_util.as_local(when):%d/%m %H:%M}"
        return result.get(self.key)

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        if self.key.endswith("_streams"):
            key = self.key.removesuffix("_streams")
            cfg = self.coordinator.cfg
            mode = stream_modes(cfg)[key]
            state = d.get("learning", {})
            history = state.get(key, {})
            manual = mode != "auto"
            return {
                "mode": mode,
                "phase": ("manual" if manual else "dynamic" if cfg.get("backend") == "auto" else "recalibrating"
                          if history.get("recalibrate") else "learned"
                          if "selected" in history else "learning"),
                "next_streams": int(mode) if manual else learning.planned(cfg, state, key),
                "samples_per_count": {n: len(v) for n, v in history.get("samples", {}).items()},
                "consecutive_drops": history.get("drops", 0),
            }
        if self.key in ("last_error", "details", "status"):
            error = d.get("last_error", {})
            if self.key == "last_error":
                return {**error, "test_status": d["status"]}
            current = error if d["status"] == "failed" else {}
            if self.key == "details":
                return {**current, "last_quality": (d.get("result") or {}).get("quality"), "skip_reason": d.get("skip_reason")}
        if self.key in ("duration", "data_used"):
            return {
                k: v
                for k, v in (d.get("result") or {}).items()
                if k.endswith(("_bytes", "_seconds", "_streams", "_intervals_mbps",
                               "_quality", "_errors", "_reductions", "_degraded", "_retries", "_timeouts", "_disconnects"))
                or k in ("quality", "unavailable_servers", "profile", "test_server", "adaptive", "download_fallback")
            }
        if self.key in ("ping", "jitter", "loss", "status"):
            meta = {
                k: v
                for k, v in (d.get("result") or {}).items()
                if k.startswith("probe_")
            }
            if self.key != "status":
                return meta
        if self.key == "summary":
            return {
                **d.get("result", {}),
                "netpulse_speed": True,
                "last_success": d.get("when"),
                "status": d["status"],
            }
        if self.key == "status":
            return {
                **meta,
                "rate_limits": d.get("limits", {}),
                "retry_at": d.get("retry_at"),
                "limited_service": d.get("limited_service"),
                "last_quality": (d.get("result") or {}).get("quality"),
                **current,
                "skip_reason": d.get("skip_reason"),
                "last_attempt": d.get("attempt"),
                "interface": self.coordinator.cfg["interface"],
            }
        return None
