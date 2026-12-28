"""LibreSpeed transfers on the same bound, route-checked NetPulse session."""

import asyncio
import os
from time import monotonic

import aiohttp

MIB = 1024 * 1024
LANES = 3
WINDOW = 15
STAGGER = 0.2
PUBLIC = (
    "https://ams.speedtest.clouvider.net/backend",
    "https://fra.speedtest.clouvider.net/backend",
)


async def select(client, guard, diagnostic):
    """Compare two HTTPS backends from the official list, discarding handshake."""
    async def probe(server):
        try:
            async with asyncio.timeout(10):
                for _ in range(2):
                    guard()
                    diagnostic["selection_requests"] = diagnostic.get("selection_requests", 0) + 1
                    start = monotonic()
                    async with client.get(server + "/empty.php", allow_redirects=False) as resp:
                        if resp.status != 200 or await resp.content.read(1):
                            return None
                return monotonic() - start, server
        except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
            raise
        except aiohttp.ClientResponseError as exc:
            if exc.status == 429:
                raise
            return None
        except (aiohttp.ClientError, TimeoutError):
            return None

    tasks = [asyncio.create_task(probe(s)) for s in PUBLIC]
    try:
        replies = [v for v in await asyncio.gather(*tasks) if v]
        if not replies:
            raise ValueError("No LibreSpeed server available")
        return min(replies)[1]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run(client, server, key, limit, guard, diagnostic, result):
    """Measure aggregate payload over elapsed time, including the staggered start."""
    upload = key == "upload"
    payload = os.urandom(MIB) if upload else None
    budget = limit * 1_000_000 if limit else None
    if budget and not upload:
        budget = budget // MIB * MIB
    reserved = received = requests = lanes = 0
    start = monotonic()
    stop = start + WINDOW + LANES * STAGGER

    async def worker(index):
        nonlocal reserved, received, requests, lanes
        await asyncio.sleep(index * STAGGER)
        first = True
        while monotonic() < stop:
            guard()
            size = MIB if upload else 100 * MIB
            if budget is not None:
                available = budget - reserved
                if available <= 0:
                    return
                # Only request whole download chunks inside the saved limit.
                unit = 1 if upload else MIB
                share = max(1, budget // unit // LANES) * unit
                size = min(size, available, share)
            reserved += size
            if first:
                lanes += 1
                first = False
            requests += 1
            diagnostic[key + "_requests"] = requests
            url = server + ("/empty.php" if upload else
                            f"/garbage.php?ckSize={(size + MIB - 1) // MIB}")
            async with client.request("POST" if upload else "GET", url,
                                      data=payload[:size] if upload else None,
                                      allow_redirects=False) as resp:
                if not 200 <= resp.status < 300:
                    raise aiohttp.ClientResponseError(resp.request_info, resp.history,
                                                       status=resp.status, headers=resp.headers)
                if upload:
                    if await resp.content.read(1):
                        raise ValueError("Unexpected payload")
                    received += size
                else:
                    if resp.content_type in ("text/html", "application/json"):
                        raise ValueError("Unexpected payload")
                    left = size
                    while left:
                        part = await resp.content.read(min(262144, left))
                        if not part:
                            raise ValueError("Incomplete download")
                        left -= len(part)
                        received += len(part)
                        diagnostic[key + "_confirmed_bytes"] = received
                diagnostic[key + "_confirmed_bytes"] = received

    tasks = [asyncio.create_task(worker(i)) for i in range(LANES)]
    try:
        done, _ = await asyncio.wait(tasks, timeout=max(0, stop - monotonic()),
                                     return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            task.result()
    finally:
        end = monotonic()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    elapsed = end - start
    if received <= 0 or elapsed <= 0:
        raise ValueError("No data")
    capped = budget is not None and received >= budget
    result[key] = round(received * 8 / elapsed / 1e6, 2)
    values = dict(bytes=received, seconds=round(elapsed, 3), requests=requests,
                  streams=lanes, budget_limited=capped, degraded=False,
                  quality="short" if capped and end < stop else "complete")
    result.update({key + "_" + k: v for k, v in values.items()})
