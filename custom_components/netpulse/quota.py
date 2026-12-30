"""Per-connection rate limits. Store only service names and UTC deadlines."""

from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import aiohttp


def deadline(error, now):
    """Retry-After is a delay or an HTTP date. Use five minutes if unusable."""
    raw = (error.headers or {}).get("Retry-After", "")
    if isinstance(raw, str):
        raw = raw.strip()
        try:
            if raw.isascii() and raw.isdecimal():
                return now + timedelta(seconds=int(raw))
            date = parsedate_to_datetime(raw)
            if date.tzinfo and date > now:
                return date.astimezone(UTC)
        except (ValueError, TypeError, OverflowError, IndexError):
            pass
    return now + timedelta(minutes=5)


def remember(limits, service, exc, now):
    if isinstance(exc, aiohttp.ClientResponseError) and exc.status == 429:
        until = deadline(exc, now).isoformat()
        limits[service] = max(until, limits.get(service, ""))
        return limits[service]
    return None


def blocked(limits, backend, now):
    for service, until in list(limits.items()):
        if datetime.fromisoformat(until) <= now:
            del limits[service]
    if backend in ("asus", "starlink", "iperf3"):
        return None
    if "ipinfo" in limits:
        return "ipinfo"
    if backend == "auto":
        if "cloudflare" in limits and "librespeed" in limits:
            return min(("cloudflare", "librespeed"), key=limits.get)
        return None
    return backend if backend in limits else None
