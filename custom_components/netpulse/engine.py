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
from datetime import UTC, datetime
from time import monotonic

import aiohttp
from yarl import URL

from .routing import GatewayResolver, WrongPath, check_gateway, resolve_exit

from . import cli, cloudflare
from . import librespeed
from .quota import remember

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


MIB = librespeed.MIB
PROBE_TIMEOUT = 5


async def transfer(client, upload, size, server=None):
    """Small comparison probe for existing dual-provider entries."""
    if server:
        url = server + ("/empty.php" if upload else f"/garbage.php?ckSize={size // MIB}")
    else:
        url = HOST + ("/__up" if upload else f"/__down?bytes={size}")
    async with client.request("POST" if upload else "GET", url, allow_redirects=False,
                              data=bytes(size) if upload else None) as resp:
        if not 200 <= resp.status < 300:
            raise aiohttp.ClientResponseError(resp.request_info, resp.history,
                                               status=resp.status, headers=resp.headers)
        count = 0
        async for part in resp.content.iter_chunked(262144):
            count += len(part)
            if count > (65536 if upload else size):
                raise ValueError("Unexpected payload")
        if not upload and count != size:
            raise ValueError("Incomplete download")


async def parallel(*jobs):
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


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


async def measure(cfg, guard, diagnostic=None, preferred=None, *, cache=None):
    if diagnostic is None:
        diagnostic = {}
    diagnostic["stage"] = "guard"
    started = monotonic()
    interface = cfg["interface"]
    backend = cfg.get("backend", "cloudflare")
    server = cfg.get("server") if backend in ("librespeed", "auto") else None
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
    async with asyncio.timeout(2400), session(interface, librespeed.LANES, **route) as client:
        diagnostic["stage"] = "provider"
        if expected_ip:
            expected_ip = await resolve_exit(expected_ip)
            guard()
        org = await verify_path(client)
        diagnostic["stage"] = "ping"
        result = await probes(interface, cfg["ping_host"], *([source_ip] if source_ip else []))
        warm = 0
        if backend == "librespeed" and not server:
            diagnostic.update(stage="server_selection", test_backend="librespeed")
            if preferred in librespeed.PUBLIC:
                server = preferred
            else:
                server = await librespeed.select(client, guard, diagnostic)
                result["selection_requests"] = diagnostic.get("selection_requests", 0)
        if backend == "auto":
            diagnostic["stage"] = "server_selection"
            await gateway_literal()
            server, warm, unavailable = await choose_server(
                client, server, guard, diagnostic.setdefault("limits", {}), diagnostic
            )
            result.update(selection_bytes=warm, unavailable_servers=unavailable,
                          selection_requests=diagnostic.get("selection_requests", 0))
        diagnostic["test_backend"] = "librespeed" if server else "cloudflare"
        binary = None
        if server and not cfg["limit"]:
            diagnostic["stage"] = "cli_setup"
            binary = await cli.executable(client, cache)
            result["cli_version"] = cli.VERSION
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
                await cloudflare.run(client, HOST, key, cfg["limit"] or 169, guard, diagnostic, result)
                continue
            diagnostic["stage"] = key
            if binary:
                await cli.run(binary, cfg, server, key, guard, result)
                continue
            await librespeed.run(client, server, key, cfg["limit"], guard, diagnostic, result)
        result["quality"] = next(q for q in ("degraded", "variable", "short", "stable", "complete")
                                 if q in (result["download_quality"], result["upload_quality"]))
        guard()
        diagnostic["stage"] = "provider_recheck"
        await verify_path(client)
        guard()
        if not binary:
            result["test_requests"] = sum(v for k, v in result.items() if k.endswith("_requests"))
        return dict(
            result,
            provider=org,
            asn=cfg["asn"],
            window_seconds=librespeed.WINDOW if server else None,
            test_server=server or HOST,
            method="librespeed_cli" if binary else "librespeed" if server else "cloudflare_p90",
            warmup_bytes=warm,
            data_used=round(
                (warm + result.get("latency_requests", 0) + result["download_bytes"] + result["upload_bytes"]) / 1000000, 3
            ),
            duration=round(monotonic() - started, 2),
        )
