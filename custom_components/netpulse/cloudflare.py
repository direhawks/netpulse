"""Sequential Cloudflare Speed Test measurements on NetPulse's bound session."""

import math
from statistics import mean
from time import monotonic

import aiohttp

DOWNLOAD = ((100_000, 10), (1_000_000, 8), (10_000_000, 6), (25_000_000, 4))
UPLOAD = ((100_000, 8), (1_000_000, 6), (10_000_000, 4))
TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=300)


def timing(headers):
    """Read all Server-Timing fields, including repeated HTTP headers."""
    durations = []
    for field in headers.getall("Server-Timing", []):
        for metric in field.split(","):
            for param in metric.split(";")[1:]:
                name, _, raw = param.partition("=")
                if name.strip().lower() == "dur":
                    try:
                        value = float(raw.strip().strip(chr(34) + "'")) / 1000
                    except ValueError:
                        continue
                    if math.isfinite(value) and value >= 0:
                        durations.append(value)
    if not durations:
        raise ValueError("Missing server timing")
    return durations[-1]


def percentile(rates):
    ordered = sorted(rates)
    position = .9 * (len(ordered) - 1)
    lo = int(position)
    hi = math.ceil(position)
    return int(ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo))


def speed(upload, size, full, server):
    seconds = server if upload else full - server
    return int(8 * size / (seconds if seconds > 0 else max(full, 1e-6)))


async def sample(client, host, upload, size):
    url = host + ("/__up" if upload else f"/__down?bytes={size}")
    body = b"0" * size if upload else None
    start = monotonic()
    async with client.request("POST" if upload else "GET", url, data=body,
                              timeout=TIMEOUT, allow_redirects=False) as response:
        headers_at = monotonic() - start
        if not 200 <= response.status < 300:
            raise aiohttp.ClientResponseError(response.request_info, response.history,
                                               status=response.status, headers=response.headers)
        received = 0
        async for part in response.content.iter_chunked(262144):
            received += len(part)
            if received > (65536 if upload else size):
                raise ValueError("Unexpected payload")
        full = monotonic() - start
        if not upload and received != size:
            raise ValueError("Incomplete download")
        accepted = response.headers.get("cf-meta-upload-bytes") if upload else None
        if accepted is not None and (not accepted.isdecimal() or int(accepted) != size):
            raise ValueError("Incomplete transfer")
        duration = min(timing(response.headers), max(0, headers_at - 1e-6))
        return full, headers_at, duration, accepted is not None


async def run(client, host, key, limit, guard, diagnostic, result):
    upload = key == "upload"
    if not upload:
        diagnostic["stage"] = "cloudflare_latency"
        times = []
        for i in range(20):
            guard()
            diagnostic["latency_requests"] = i + 1
            _, elapsed, server, _ = await sample(client, host, False, 1)
            times.append((elapsed - server) * 1000)
        result.update(latency_requests=20, cloudflare_latency_ms=round(mean(times), 2),
                      cloudflare_jitter_ms=round(mean(abs(a-b) for a, b in zip(times, times[1:])), 2))
    diagnostic["stage"] = key
    start = monotonic()
    rates = []
    total = confirmed = 0
    plan = UPLOAD if upload else DOWNLOAD
    for size, repeats in plan:
        for _ in range(repeats):
            if total + size > limit * 1_000_000:
                break
            guard()
            diagnostic[key + "_requests"] = len(rates) + 1
            full, _, server, ack = await sample(client, host, upload, size)
            rates.append(speed(upload, size, full, server))
            total += size
            confirmed += int(ack)
            diagnostic[key + "_confirmed_bytes"] = total
    capped = len(rates) < sum(n for _, n in plan)
    values = dict(bytes=total, seconds=round(monotonic() - start, 3), streams=1,
                  requests=len(rates), quality="short" if capped else "complete",
                  budget_limited=capped, degraded=False, percentile_bps=percentile(rates))
    if upload:
        values["acknowledged_requests"] = confirmed
    result.update({key + "_" + k: v for k, v in values.items()})
    result[key] = round(values["percentile_bps"] / 1e6, 2)
