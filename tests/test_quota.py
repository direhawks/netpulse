import asyncio
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp

from custom_components.netpulse import Runner, engine, identity, quota
from custom_components.netpulse.sensor import Reading


def limited(value=None):
    return aiohttp.ClientResponseError(None, (), status=429,
        headers={} if value is None else {"Retry-After": value})


class QuotaTests(IsolatedAsyncioTestCase):
    def test_deadlines(self):
        now = datetime(2026, 1, 1, tzinfo=UTC)
        later = now + timedelta(seconds=900)
        for header in ("900", format_datetime(later, usegmt=True)):
            self.assertEqual(quota.deadline(limited(header), now), later)
        for header in (None, "bad", "-2", "9" * 100):
            self.assertEqual(quota.deadline(limited(header), now), now + timedelta(minutes=5))
        limits = {}
        quota.remember(limits, "ipinfo", limited("900"), now)
        self.assertEqual(quota.blocked(limits, "auto", now), "ipinfo")
        self.assertIsNone(quota.blocked(limits, "auto", later))

    async def test_auto_respects_server_pause(self):
        limits = {}
        with patch.object(engine, "transfer", AsyncMock(side_effect=[limited("600"), None, None])):
            selected, _, _ = await engine.choose_server(None, "demo", lambda: None, limits)
        self.assertEqual(selected, "demo")
        self.assertIn("cloudflare", limits)
        with patch.object(engine, "transfer", AsyncMock()) as probe:
            self.assertEqual(await engine.choose_server(None, "demo", lambda: None, limits),
                             ("demo", 0, 1))
            probe.assert_not_awaited()

    async def test_restart_and_expiry(self):
        cfg = {"name": "Demo", "enabled": False, "interface": "eth0", "asn": 123, "limit": 64}

        def runner(saved):
            r = object.__new__(Runner)
            r.cfg = cfg
            r.hass = MagicMock()
            r.config_entry = MagicMock()
            r.hass.config.language = "da"
            r.lock = asyncio.Lock()
            r.store = AsyncMock()
            r.store.async_load.return_value = json.loads(json.dumps(saved))
            r.async_set_updated_data = lambda data: setattr(r, "data", data)
            return r

        r = runner({"identity": identity(cfg), "status": "ok", "result": {"download": 101}})
        await r.start()
        with patch("custom_components.netpulse.measure", AsyncMock(side_effect=limited("600"))) as op:
            await r.execute(None)
            self.assertEqual(r.data["status"], "failed")
            self.assertIn("For mange", Reading(r, "last_error").native_value)
            r = runner(r.store.async_save.await_args.args[0])
            await r.start()
            await r.execute("next slot")
            await r.execute(None)
            self.assertEqual(op.await_count, 1)
            self.assertEqual(r.data["status"], "skipped")
            self.assertEqual(r.data["result"]["download"], 101)
            r.data["limits"]["cloudflare"] = "2020-01-01T00:00:00+00:00"
            op.side_effect = None
            op.return_value = {"download": 110}
            await r.execute(None)
            self.assertEqual(op.await_count, 2)
            self.assertEqual(r.data["status"], "ok")
            self.assertEqual(Reading(r, "last_error").native_value, "OK")
            self.assertFalse(r.data["limits"])
