"""IPv4 probes. Never fall back to an unbound socket."""

import asyncio
import itertools
import ipaddress
import os
import re
import socket
import statistics
import struct
import time
from contextlib import closing
from time import monotonic

import aiohttp
from yarl import URL

from .routing import GatewayResolver, WrongPath, check_gateway, resolve_exit

HOST = "https://speed.cloudflare.com"
INFO = "https://ipinfo.io/json"


class WrongProvider(Exception):
    """The selected link is using another provider."""


def bound_socket(interface, info, source_ip=None):
    family, kind, proto, *_ = info
    sock = socket.socket(family, kind, proto)
    try:
        sock.setsockopt(
            socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0"
        )
        if source_ip:
            sock.bind((source_ip, 0))
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def session(interface, streams=4, *, source_ip=None, gateway=None):
    connector = aiohttp.TCPConnector(
        family=socket.AF_INET,
        limit=streams,
        socket_factory=lambda info: bound_socket(interface, info, source_ip),
        **({"resolver": GatewayResolver(interface, source_ip, gateway)} if gateway else {}),
    )
    return aiohttp.ClientSession(
        connector=connector,
        timeout=aiohttp.ClientTimeout(total=35, sock_connect=6),
        headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
        raise_for_status=True,
        cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False,
    )


async def provider(client):
    """Use the compact endpoint first. Never retry quota or auth errors."""
    for url in ("https://ipinfo.io/org", INFO):
        try:
            async with client.get(
                url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=9)
            ) as resp:
                if resp.status != 200:
                    raise aiohttp.ClientResponseError(
                        resp.request_info, resp.history, status=resp.status
                    )
                if url == INFO:
                    info = await resp.json(content_type=None)
                    value = info.get("org") if isinstance(info, dict) else None
                else:
                    value = await resp.text()
                match = re.fullmatch(r"AS(\d+) +(.+)", str(value).strip())
                if not match:
                    raise ValueError("Invalid network identity")
                return int(match[1]), match[2]
        except aiohttp.ClientResponseError as exc:
            if url == INFO or (exc.status < 500 and exc.status != 404):
                raise
        except (OSError, aiohttp.ClientError, ValueError):
            if url == INFO:
                raise


async def public_identity(client, expected_ip):
    """Strict check: obtain IP and ASN together, using the same bound session."""
    async with client.get(
        INFO, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=9)
    ) as resp:
        if resp.status != 200:
            raise aiohttp.ClientResponseError(
                resp.request_info, resp.history, status=resp.status
            )
        info = await resp.json(content_type=None)
        if not isinstance(info, dict) or info.get("ip") != expected_ip:
            raise WrongPath("Public IP mismatch")
        match = re.fullmatch(r"AS(\d+) +(.+)", str(info.get("org")).strip())
        if not match:
            raise ValueError("Invalid network identity")
        return int(match[1]), match[2]


async def detect(interface, *, source_ip=None, gateway=None, expected_ip=None):
    async with session(interface, source_ip=source_ip, gateway=gateway) as client:
        if expected_ip:
            return await public_identity(client, await resolve_exit(expected_ip))
        return await provider(client)


async def verify(client, expected, diagnostic=None, *, expected_ip=None):
    asn, org = await (public_identity(client, expected_ip) if expected_ip else provider(client))
    if diagnostic is not None:
        diagnostic.update(detected_asn=asn, detected_provider=org[:150])
    if asn != expected:
        raise WrongProvider
    return org


# Per-direction scheduling window, warm-up bytes per stream and adaptive target.
PROFILES = {
    "quick": (3, 25000, 0.3),
    "normal": (7, 100000, 0.65),
    "precise": (15, 250000, 1.0),
}
MIB = 1048576
BLOCK = bytes(256 * 1024)


async def transfer(client, upload, size, server=None):
    """Reuse a bounded upload buffer, leaving backpressure to aiohttp."""
    if server:
        url = server + (
            "/empty.php" if upload else f"/garbage.php?ckSize={size // MIB}"
        )
    else:
        url = HOST + ("/__up" if upload else f"/__down?bytes={size}")
    sent = 0
    submitted = None

    async def body():
        nonlocal sent, submitted
        while sent < size:
            chunk = BLOCK[: size - sent]
            sent += len(chunk)
            yield chunk
            # Local writer progress is not a remote TCP acknowledgement.
            if sent == size:
                submitted = monotonic()

    kw = (
        {
            "data": body(),
            "headers": {
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
            },
        }
        if upload
        else {}
    )
    async with client.request(
        "POST" if upload else "GET", url, allow_redirects=False, **kw
    ) as resp:
        headers_at = monotonic()
        if not 200 <= resp.status < 300:
            raise aiohttp.ClientResponseError(
                resp.request_info, resp.history, status=resp.status
            )
        if upload and sent != size:
            raise ValueError("Incomplete transfer")
        count = 0
        async for part in resp.content.iter_chunked(len(BLOCK)):
            count += len(part)
            if count > (65536 if upload else size):
                raise ValueError("Unexpected payload")
        if not upload and count != size:
            raise ValueError("Incomplete download")
        if upload and submitted is not None:
            return max(0.0, headers_at - submitted)
        return None


async def parallel(*jobs):
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def stream_modes(cfg):
    download = cfg.get("streams", "4")
    return {"download": download, "upload": cfg.get("upload_streams", download)}


async def calibrate(client, upload, size, server, guard, budget):
    """Compare warmed batches, preferring fewer streams within 5% of peak."""
    scores = {}
    used = 0
    for count in (4, 8, 12, 16):
        if server and not upload and count * MIB > budget:
            break
        guard()
        batch = count * MIB if server and not upload else size * 16
        block, extra = divmod(batch, count)
        begin = monotonic()
        await parallel(*(
            transfer(client, upload, block + int(i < extra), server)
            for i in range(count)
        ))
        elapsed = max(monotonic() - begin, 0.000001)
        scores[count] = batch / elapsed
        used += batch
    threshold = max(scores.values(), default=0) * 0.95
    return next((n for n, rate in scores.items() if rate >= threshold), 4), used


async def throughput(
    client,
    upload,
    mb,
    *,
    streams=4,
    profile="normal",
    server=None,
    adaptive=True,
    stats=None,
    guard=None,
):
    """Reserve each block before yielding. Count only complete responses."""
    window, _, target = PROFILES[profile]
    unit = MIB if server and not upload else 1
    remaining = (mb * 1000000 // unit) * unit
    streams = min(streams, remaining // unit)
    initial = min(2000000, remaining // streams)
    ceiling = 8_000_000 if upload or not server else 16_000_000
    # Keep several blocks in flight near the end of a gigabit run.
    if adaptive:
        ceiling = min(ceiling, max(initial, remaining // (streams * 3)))
    floor = max(unit, 125000)
    budget = remaining
    buckets = [0] * window
    retries = timeouts = disconnects = completed = 0
    failed = None
    max_wait = 0.0
    start = monotonic()

    async def stream():
        nonlocal remaining, ceiling, failed, retries, timeouts, disconnects
        nonlocal completed, max_wait
        total = 0
        size = initial
        while remaining and monotonic() - start < window:
            if guard:
                guard()
            n = min(remaining, max(unit, (min(size, ceiling) // unit) * unit))
            remaining -= n
            before = monotonic()
            try:
                wait = await transfer(client, upload, n, server)
            except (TimeoutError, aiohttp.ServerDisconnectedError, ConnectionResetError) as exc:
                # A failed block may have consumed its entire reservation. A
                # replacement must use fresh budget and pass the guard again.
                if failed is not None:
                    raise
                failed = exc
                if isinstance(exc, TimeoutError):
                    timeouts += 1
                else:
                    disconnects += 1
                if remaining and monotonic() - start < window:
                    retries += 1
                    size = initial
                    continue
                break
            except aiohttp.ClientResponseError as exc:
                if exc.status != 403 or server or upload or not adaptive or n <= initial:
                    raise
                # A rejected block contributes no payload. Return its reservation
                # once and permanently cap this run at the initial block size.
                ceiling = initial
                remaining += n
                if stats is not None:
                    stats["download_fallback"] = "HTTP 403"
                continue
            completed += 1
            second = int(monotonic() - start)
            if second < window:
                buckets[second] += n
            if isinstance(wait, float):
                max_wait = max(max_wait, wait)
            total += n
            if adaptive:
                size = max(
                    floor,
                    min(ceiling, int(n * target / max(monotonic() - before, 0.001))),
                )
        return total

    total = sum(await parallel(*(stream() for _ in range(streams))))
    elapsed = monotonic() - start
    # Only use a fixed window when nearly all attempted payload was
    # confirmed in it. Never count unconfirmed bytes or drop idle seconds.
    attempted = budget - remaining
    in_window = sum(buckets)
    sufficient = completed >= 8 and total * 10 >= attempted * 9
    if failed is not None and not sufficient:
        raise failed
    if not total or elapsed <= 0:
        raise ValueError("No data")
    # Normal requests scheduled just before the deadline need time to drain.
    bounded = (elapsed >= window + 2 and sufficient
               and in_window * 10 >= attempted * 9)
    measured, seconds = (in_window, window) if bounded else (total, elapsed)
    if stats is not None:
        key = "upload" if upload else "download"
        stats[key + "_bytes"] = total
        stats[key + "_seconds"] = round(elapsed, 3)
        stats[key + "_streams"] = streams
        stats[key + "_measured_bytes"] = measured
        stats[key + "_measured_seconds"] = round(seconds, 3)
        stats[key + "_intervals_mbps"] = [
            round(n * 8 / 1e6, 3) for n in buckets[:int(elapsed)]
        ]
        stats[key + "_timeouts"] = timeouts
        stats[key + "_disconnects"] = disconnects
        stats[key + "_retries"] = retries
        stats[key + "_degraded"] = failed is not None or bounded
        if upload:
            stats["upload_max_response_wait_seconds"] = round(max_wait, 3)
    return round(measured * 8 / seconds / 1000000, 2)


def request(seq, token):
    packet = struct.pack("!BBHHH", 8, 0, 0, 0, seq) + token
    value = sum(n for (n,) in struct.iter_unpack("!H", packet))
    while value >> 16:
        value = (value & 65535) + (value >> 16)
    return packet[:2] + struct.pack("!H", 65535 - value) + packet[4:]


def sample(interface, host, kind, source_ip=None):
    """Run in a worker. Linux datagrams omit the IPv4 header, raw replies include it."""
    times = []
    with closing(
        bound_socket(interface, (socket.AF_INET, kind, socket.IPPROTO_ICMP), source_ip)
    ) as sock:
        token = os.urandom(12)
        for seq in range(10):
            packet = request(seq, token)
            sock.settimeout(1)
            start = monotonic()
            sock.sendto(packet, (host, 0))
            while (left := 1 - (monotonic() - start)) > 0:
                sock.settimeout(left)
                try:
                    reply, addr = sock.recvfrom(1024)
                except TimeoutError:
                    break
                if addr[0] != host or not reply:
                    continue
                if kind == socket.SOCK_RAW:
                    reply = reply[(reply[0] & 15) * 4 :]
                if reply[:2] == b"\x00\x00" and reply[6:] == packet[6:]:
                    times.append((monotonic() - start) * 1000)
                    break
            time.sleep(0.1)
    return times


def statistics_for(times):
    return {
        "ping": round(statistics.median(times), 2) if times else None,
        "jitter": round(
            statistics.mean(abs(a - b) for a, b in itertools.pairwise(times)), 2
        )
        if len(times) > 1
        else None,
        "loss": (10 - len(times)) * 10,
    }


async def probes(interface, host, source_ip=None):
    errors = []
    for kind, method in (
        (socket.SOCK_DGRAM, "icmp_dgram"),
        (socket.SOCK_RAW, "icmp_raw"),
    ):
        try:
            times = await asyncio.to_thread(
                sample, interface, host, kind, *([source_ip] if source_ip else [])
            )
        except OSError as err:
            errors.append(f"{method}: {err}")
            continue
        return dict(
            statistics_for(times), probe_method=method, probe_replies=len(times)
        )
    return {
        "ping": None,
        "jitter": None,
        "loss": None,
        "probe_method": "unavailable",
        "probe_error": " / ".join(errors),
    }


async def measure(cfg, guard, diagnostic=None, plans=None):
    if diagnostic is None:
        diagnostic = {}
    diagnostic["stage"] = "guard"
    started = monotonic()
    interface = cfg["interface"]
    profile = cfg.get("profile", "normal")
    modes = stream_modes(cfg)
    capacity = max(16 if mode == "auto" else int(mode) for mode in modes.values())
    adaptive = cfg.get("adaptive", True)
    server = cfg["server"] if cfg.get("backend") == "librespeed" else None
    source_ip = cfg.get("source_ip")
    gateway = cfg.get("gateway")
    expected_ip = cfg.get("expected_ip")
    route = {key: value for key, value in (
        ("source_ip", source_ip), ("gateway", gateway)
    ) if value}

    async def verify_path(client):
        if not expected_ip:
            return await verify(client, cfg["asn"], diagnostic)
        # Fresh connection avoids verifying a pooled IPinfo connection after a route change.
        async with session(interface, **route) as check:
            return await verify(check, cfg["asn"], diagnostic, expected_ip=expected_ip)

    async def gateway_literal():
        # aiohttp skips resolution for literal IPv4 hosts.
        if gateway and server:
            host = URL(server).host
            try:
                address = ipaddress.IPv4Address(host)
            except ValueError:
                return
            await asyncio.to_thread(check_gateway, interface, str(address), source_ip, gateway)

    guard()
    async with asyncio.timeout(165), session(interface, capacity, **route) as client:
        diagnostic["stage"] = "provider"
        if expected_ip:
            expected_ip = await resolve_exit(expected_ip)
            guard()
        org = await verify_path(client)
        diagnostic["stage"] = "ping"
        result = await probes(interface, cfg["ping_host"], *([source_ip] if source_ip else []))
        warm = 0
        for key in ("download", "upload"):
            guard()
            if key == "upload" and expected_ip:
                diagnostic["stage"] = "provider_recheck"
                await verify_path(client)
            if gateway:
                diagnostic["stage"] = "route"
                await gateway_literal()
            guard()
            upload = key == "upload"
            mode = modes[key]
            choice = (plans or {}).get(key) if mode == "auto" else int(mode)
            streams = choice or 16
            count = streams
            size = PROFILES[profile][1]
            if server and not upload:
                size = MIB
                count = min(streams, max(1, cfg["limit"] // 8))
            diagnostic["stage"] = key + "_warmup"
            await parallel(
                *(transfer(client, upload, size, server) for _ in range(count))
            )
            warm += size * count
            if choice is None:
                diagnostic["stage"] = key + "_calibration"
                streams, used = await calibrate(
                    client, upload, size, server, guard, cfg["limit"] * 1_000_000
                )
                result[key + "_calibration_bytes"] = used
                warm += used
            guard()
            diagnostic["stage"] = key
            result[key] = await throughput(
                client,
                upload,
                cfg["limit"],
                streams=streams,
                profile=profile,
                server=server,
                adaptive=adaptive,
                stats=result,
                guard=guard,
            )
        guard()
        diagnostic["stage"] = "provider_recheck"
        await verify_path(client)
        guard()
        return dict(
            result,
            provider=org,
            asn=cfg["asn"],
            profile=profile,
            adaptive=adaptive,
            test_server=server or HOST,
            warmup_bytes=warm,
            data_used=round(
                (warm + result["download_bytes"] + result["upload_bytes"]) / 1000000, 3
            ),
            duration=round(monotonic() - started, 2),
        )
