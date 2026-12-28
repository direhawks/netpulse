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
from contextvars import ContextVar
from datetime import UTC, datetime
from time import monotonic

import aiohttp
from yarl import URL

from .routing import GatewayResolver, WrongPath, check_gateway, resolve_exit

from . import cloudflare
from .sampling import Samples
from .quota import remember

sample_origin = ContextVar("sample_origin", default=None)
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
                        resp.request_info, resp.history, status=resp.status, headers=resp.headers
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
                resp.request_info, resp.history, status=resp.status, headers=resp.headers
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
    "normal": (15, 100000, 0.65),
    "precise": (30, 250000, 1.0),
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
                resp.request_info, resp.history, status=resp.status, headers=resp.headers
            )
        if upload and sent != size:
            raise ValueError("Incomplete transfer")
        origin = sample_origin.get()
        bins = {}
        count = 0
        async for part in resp.content.iter_chunked(len(BLOCK)):
            count += len(part)
            if not upload and origin is not None:
                second = int(monotonic() - origin)
                bins[second] = bins.get(second, 0) + len(part)
            if count > (65536 if upload else size):
                raise ValueError("Unexpected payload")
        if not upload and count != size:
            raise ValueError("Incomplete download")
        if upload and submitted is not None:
            return max(0.0, headers_at - submitted)
        return bins if origin is not None and not upload else None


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


# Bound HTTP volume independently of the payload and elapsed-time limits.
REQUEST_LIMIT = 24
BLOCK_TIMEOUT = 10
PROBE_TIMEOUT = 5
DRAIN = 3
TRANSIENT = (TimeoutError, aiohttp.ServerDisconnectedError, ConnectionResetError,
             aiohttp.ClientPayloadError)
RETRY_STATUS = (500, 502, 503, 504)


async def probe_batch(client, upload, sizes, server, guard):
    """Tolerate isolated transport errors only. Don't mask HTTP policy failures."""
    async def probe(size):
        guard()
        try:
            async with asyncio.timeout(PROBE_TIMEOUT):
                await transfer(client, upload, size, server)
        except TRANSIENT as exc:
            return exc
        except aiohttp.ClientResponseError as exc:
            if exc.status not in RETRY_STATUS:
                raise
            return exc
        return size

    results = await parallel(*(probe(n) for n in sizes))
    errors = [v for v in results if isinstance(v, Exception)]
    if errors and (len(errors) > len(sizes) // 4):
        raise errors[0]
    return sum(v for v in results if isinstance(v, int)), len(errors)


async def choose_server(client, server, guard, limits=None, counters=None):
    """Compare equal small transfers. Only contact the two opted-in services."""
    if limits is None:
        limits = {}
    if "cloudflare" in limits:
        return server, 0, 1
    if "librespeed" in limits:
        return None, 0, 1

    async def trial(candidate):
        start = monotonic()
        used = 0
        try:
            async with asyncio.timeout(2 * PROBE_TIMEOUT):
                for upload, size in ((False, 2 * MIB), (True, 1_000_000)):
                    guard()
                    if counters is not None:
                        counters["selection_requests"] = counters.get("selection_requests", 0) + 1
                    await transfer(client, upload, size, candidate)
                    used += size
        except (WrongPath, aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
            raise
        except (aiohttp.ClientError, TimeoutError, ConnectionResetError, ValueError) as exc:
            remember(limits, "librespeed" if candidate else "cloudflare", exc, datetime.now(UTC))
            return candidate, None, used, exc
        return candidate, monotonic() - start, used, None

    trials = await parallel(trial(None), trial(server))
    available = [r for r in trials if r[1] is not None]
    if not available:
        for candidate, _, _, error in trials:
            if isinstance(error, aiohttp.ClientResponseError) and error.status == 429:
                error.netpulse_service = "librespeed" if candidate else "cloudflare"
                raise error
        raise trials[0][3]
    best = min(available, key=lambda r: r[1])
    return best[0], sum(r[2] for r in trials), len(trials) - len(available)


async def throughput(
    client, upload, mb, *, streams=4, profile="normal", server=None,
    adaptive=True, stats=None, guard=None, dynamic=False, diagnostic=None,
):
    """Bounded worker pool, with all reservations made on the event loop."""
    window, _, target = PROFILES[profile]
    unit = MIB if server and not upload else 1
    budget = remaining = mb * 1000000 // unit * unit
    streams = min(streams, remaining // unit)
    initial = min(2000000, remaining // streams)
    ceiling = 8_000_000 if upload else 32_000_000
    if adaptive:
        ceiling = min(ceiling, max(initial, remaining // (streams * 3)))
    if upload and server:
        ceiling = min(ceiling, 2_000_000)
    floor = max(unit, 125000)
    samples = Samples(window)
    active = min(2, streams) if dynamic else streams
    request_limit = REQUEST_LIMIT if adaptive else 48
    started = scheduled = 0
    key = "upload" if upload else "download"
    peak = successes = retries = timeouts = disconnects = errors = reductions = 0
    failed = None
    max_wait = 0.0
    pending = set()
    sizes = []
    limit = window
    start = monotonic()

    async def block(n, timeout):
        nonlocal started
        started += 1
        if diagnostic is not None:
            diagnostic[key + "_requests"] = started
        before = monotonic()
        token = sample_origin.set(start)
        try:
            async with asyncio.timeout(timeout):
                result = await transfer(client, upload, n, server)
        except TRANSIENT + (aiohttp.ClientResponseError,) as exc:
            result = exc
        finally:
            sample_origin.reset(token)
        return n, monotonic() - before, result

    try:
        while True:
            if guard:
                guard()
            elapsed = monotonic() - start
            if (elapsed >= window and limit == window and remaining and started < request_limit
                    and samples.extend()):
                limit += samples.extra
            while (remaining and elapsed < limit and len(pending) < active
                   and scheduled < request_limit):
                size = sizes.pop() if sizes else initial
                n = min(remaining, max(unit, min(size, ceiling) // unit * unit))
                scheduled += 1
                remaining -= n
                pending.add(asyncio.create_task(block(n, min(BLOCK_TIMEOUT, limit + DRAIN - elapsed))))
                peak = max(peak, len(pending))
            if not pending:
                break
            done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                pending.remove(task)
                n, duration, result = task.result()
                if isinstance(result, aiohttp.ClientResponseError):
                    if result.status == 403 and not server and not upload and adaptive and n > initial:
                        ceiling = initial
                        remaining += n  # No download payload on a rejected GET.
                        if stats is not None:
                            stats["download_fallback"] = "HTTP 403"
                        continue
                    if result.status == 413 and upload and n > floor and remaining:
                        ceiling = min(ceiling, max(floor, n // 2))
                        reductions += 1
                        # POST reservations stay spent, including rejected bodies.
                        continue
                    if result.status not in RETRY_STATUS:
                        raise result
                if isinstance(result, Exception):
                    failed = result
                    errors += 1
                    timeouts += int(isinstance(result, TimeoutError))
                    disconnects += int(not isinstance(result, (TimeoutError, aiohttp.ClientResponseError)))
                    if errors > min(4, max(1, streams // 2)):
                        raise result
                    if dynamic:
                        active = max(1, active // 2)
                        successes = 0
                    if remaining and scheduled < request_limit and monotonic() - start < limit:
                        retries += 1
                        sizes.append(max(floor, n // 2) if adaptive else n)
                    continue
                samples.add(n, monotonic() - start, result)
                if diagnostic is not None:
                    diagnostic[key + "_confirmed_bytes"] = samples.total
                if isinstance(result, float):
                    max_wait = max(max_wait, result)
                if dynamic:
                    successes += 1
                    if successes >= active and active < streams:
                        active = min(streams, active * 2)
                        successes = 0
                if adaptive:
                    # Aim for one second of work per socket. Slow paths shrink
                    # blocks while fast paths reuse the same larger transfers.
                    next_size = max(floor, int(n * target / max(duration, .001)))
                    sizes.append(next_size)
    finally:
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    values, rate = samples.summary(monotonic() - start, budget - remaining, limit, failed)
    if reductions:
        values.update(degraded=True, quality="degraded")
    if stats is not None:
        values.update(requests=started, request_limit_reached=bool(remaining and started >= request_limit),
                      streams=peak, peak_streams=peak, timeouts=timeouts,
                      disconnects=disconnects, retries=retries, errors=errors,
                      size_reductions=reductions)
        if upload:
            values["max_response_wait_seconds"] = round(max_wait, 3)
        stats.update({key + "_" + k: v for k, v in values.items()})
    return rate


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
    capacity = max(4 if mode == "auto" else int(mode) for mode in modes.values())
    adaptive = cfg.get("adaptive", True)
    server = cfg["server"] if cfg.get("backend") in ("librespeed", "auto") else None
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
    async with asyncio.timeout(2400), session(interface, capacity, **route) as client:
        diagnostic["stage"] = "provider"
        if expected_ip:
            expected_ip = await resolve_exit(expected_ip)
            guard()
        org = await verify_path(client)
        diagnostic["stage"] = "ping"
        result = await probes(interface, cfg["ping_host"], *([source_ip] if source_ip else []))
        warm = 0
        if cfg.get("backend") == "auto":
            diagnostic["stage"] = "server_selection"
            await gateway_literal()
            server, warm, unavailable = await choose_server(
                client, server, guard, diagnostic.setdefault("limits", {}), diagnostic
            )
            result.update(selection_bytes=warm, unavailable_servers=unavailable,
                          selection_requests=diagnostic.get("selection_requests", 0))
        diagnostic["test_backend"] = "librespeed" if server else "cloudflare"
        for key in ("download", "upload"):
            guard()
            if key == "upload" and expected_ip:
                diagnostic["stage"] = "provider_recheck"
                await verify_path(client)
            if gateway:
                diagnostic["stage"] = "route"
                await gateway_literal()
            guard()
            if server is None:
                await cloudflare.run(client, HOST, key, cfg["limit"], guard, diagnostic, result)
                continue
            upload = key == "upload"
            mode = modes[key]
            streams = (plans or {}).get(key, 4) if mode == "auto" else int(mode)
            count = 0 if result.get("selection_requests") else min(2, streams)
            size = MIB if server and not upload else PROFILES[profile][1]
            diagnostic["stage"] = key + "_warmup"
            diagnostic[key + "_warmup_requests"] = count
            confirmed, errors = (await probe_batch(client, upload, [size] * count, server, guard)
                                 if count else (0, 0))
            warm += confirmed
            result[key + "_warmup_requests"] = count
            result[key + "_warmup_errors"] = errors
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
                dynamic=mode == "auto",
                diagnostic=diagnostic,
            )
            if errors:
                result[key + "_degraded"] = True
                result[key + "_quality"] = "degraded"
        result["quality"] = next(q for q in ("degraded", "variable", "short", "stable", "complete")
                                 if q in (result["download_quality"], result["upload_quality"]))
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
            method="librespeed" if server else "cloudflare_p90",
            warmup_bytes=warm,
            test_requests=sum(v for k, v in result.items() if k.endswith("_requests")),
            data_used=round(
                (warm + result.get("latency_requests", 0) + result["download_bytes"] + result["upload_bytes"]) / 1000000, 3
            ),
            duration=round(monotonic() - started, 2),
        )
