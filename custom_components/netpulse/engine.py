"""IPv4 probes. Never fall back to an unbound socket."""

import asyncio
import itertools
import os
import re
import socket
import statistics
import struct
import time
from contextlib import closing
from time import monotonic

import aiohttp

HOST = "https://speed.cloudflare.com"
INFO = "https://ipinfo.io/json"


class WrongProvider(Exception):
    """The selected link is using another provider."""


def bound_socket(interface, info):
    family, kind, proto, *_ = info
    sock = socket.socket(family, kind, proto)
    try:
        sock.setsockopt(
            socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0"
        )
        sock.setblocking(False)
        return sock
    except BaseException:
        sock.close()
        raise


def session(interface):
    connector = aiohttp.TCPConnector(
        family=socket.AF_INET,
        limit=4,
        socket_factory=lambda info: bound_socket(interface, info),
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
    async with client.get(
        INFO, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=9)
    ) as resp:
        info = await resp.json(content_type=None)
        match = (
            re.fullmatch(r"AS(\d+) (.+)", str(info.get("org", "")))
            if isinstance(info, dict)
            else None
        )
        if resp.status != 200 or not match:
            raise ValueError("Invalid network identity")
        return int(match[1]), match[2]


async def detect(interface):
    async with session(interface) as client:
        return await provider(client)


async def verify(client, expected):
    asn, org = await provider(client)
    if asn != expected:
        raise WrongProvider
    return org


async def transfer(client, upload, size):
    url = HOST + ("/__up" if upload else f"/__down?bytes={size}")
    kw = {"data": bytes(size)} if upload else {}
    async with client.request(
        "POST" if upload else "GET", url, allow_redirects=False, **kw
    ) as resp:
        if not 200 <= resp.status < 300:
            raise ValueError("Unexpected response")
        count = 0
        async for part in resp.content.iter_chunked(65536):
            count += len(part)
            if count > max(size, 65536):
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


async def throughput(client, upload, mb):
    # Independent streams with a fixed combined budget. Adapt to slow uplinks.
    remaining = mb * 1000000
    start = monotonic()

    async def stream():
        nonlocal remaining
        total = 0
        size = min(2000000, mb * 250000)
        while remaining and monotonic() - start < 7:
            n = min(size, remaining)
            remaining -= n
            before = monotonic()
            await transfer(client, upload, n)
            total += n
            size = max(
                125000, min(8000000, int(n * 0.6 / max(monotonic() - before, 0.001)))
            )
        return total

    total = sum(await parallel(*(stream() for _ in range(4))))
    elapsed = monotonic() - start
    if not total or elapsed <= 0:
        raise ValueError("No data")
    return round(total * 8 / elapsed / 1000000, 2)


def request(seq, token):
    packet = struct.pack("!BBHHH", 8, 0, 0, 0, seq) + token
    value = sum(n for (n,) in struct.iter_unpack("!H", packet))
    while value >> 16:
        value = (value & 65535) + (value >> 16)
    return packet[:2] + struct.pack("!H", 65535 - value) + packet[4:]


def sample(interface, host, kind):
    """Run in a worker. Linux datagrams omit the IPv4 header, raw replies include it."""
    times = []
    with closing(
        bound_socket(interface, (socket.AF_INET, kind, socket.IPPROTO_ICMP))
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


async def probes(interface, host):
    errors = []
    for kind, method in (
        (socket.SOCK_DGRAM, "icmp_dgram"),
        (socket.SOCK_RAW, "icmp_raw"),
    ):
        try:
            times = await asyncio.to_thread(sample, interface, host, kind)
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


async def measure(cfg, guard):
    interface = cfg["interface"]
    guard()
    async with asyncio.timeout(110), session(interface) as client:
        org = await verify(client, cfg["asn"])
        result = await probes(interface, cfg["ping_host"])
        for key in ("download", "upload"):
            guard()
            await parallel(
                *(transfer(client, key == "upload", 25000) for _ in range(4))
            )
            result[key] = await throughput(client, key == "upload", cfg["limit"])
        guard()
        await verify(client, cfg["asn"])
        guard()
        return dict(result, provider=org, asn=cfg["asn"])
