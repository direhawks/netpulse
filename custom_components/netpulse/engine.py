"""IPv4 probes. Never fall back to an unbound socket."""

import asyncio
import itertools
import os
import re
import socket
import statistics
import struct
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


async def throughput(client, upload, mb):
    # Four concurrent streams. Each round is at most 4 MB, including uploads.
    limit = mb * 1000000
    total = 0
    start = monotonic()
    while total < limit and monotonic() - start < 7:
        size = min(1000000, (limit - total) // 4)
        tasks = [asyncio.create_task(transfer(client, upload, size)) for _ in range(4)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        total += 4 * size
    elapsed = monotonic() - start
    if not total or elapsed <= 0:
        raise ValueError("No data")
    return round(total * 8 / elapsed / 1000000, 2)


async def probes(interface, host):
    """Linux ping socket. The kernel supplies the checksum and identifier."""
    loop = asyncio.get_running_loop()
    times = []
    with closing(
        bound_socket(
            interface, (socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
        )
    ) as sock:
        await loop.sock_connect(sock, (host, 0))
        token = os.urandom(12)
        for seq in range(10):
            packet = struct.pack("!BBHHH", 8, 0, 0, 0, seq) + token
            start = monotonic()
            await loop.sock_sendall(sock, packet)
            try:
                async with asyncio.timeout(1):
                    while True:
                        reply = await loop.sock_recv(sock, 128)
                        if reply[:2] == b"\x00\x00" and reply[6:] == packet[6:]:
                            times.append((monotonic() - start) * 1000)
                            break
            except TimeoutError:
                continue
            await asyncio.sleep(0.1)
    return {
        "ping": round(statistics.median(times), 2) if times else None,
        "jitter": round(
            statistics.mean(abs(a - b) for a, b in itertools.pairwise(times)), 2
        )
        if len(times) > 1
        else None,
        "loss": (10 - len(times)) * 10,
    }


async def measure(cfg, guard):
    interface = cfg["interface"]
    guard()
    async with asyncio.timeout(110), session(interface) as client:
        org = await verify(client, cfg["asn"])
        try:
            result = await probes(interface, cfg["ping_host"])
        except OSError:
            result = {"ping": None, "jitter": None, "loss": None}
        for key in ("download", "upload"):
            guard()
            await transfer(client, key == "upload", 100000)
            result[key] = await throughput(client, key == "upload", cfg["limit"])
        guard()
        await verify(client, cfg["asn"])
        guard()
        return dict(result, provider=org, asn=cfg["asn"])
