"""Bounded, router-hosted iPerf3 tests over an existing private route."""
import asyncio
import ipaddress
import json
import math
import re
import shutil
import stat
import subprocess
from pathlib import Path
from time import monotonic

from .engine import probes
from .routing import WrongPath

BACKEND = "iperf3"
PORT = 5201
SECONDS = 10
STREAMS = 4
TIMEOUT = 100
SERVER_TIMEOUT = 40
CHECK = "timeout -k 2 5 /usr/bin/iperf3 --version"
NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class IperfError(RuntimeError):
    """Fixed, non-sensitive diagnostic message."""


def host(raw):
    address = ipaddress.IPv4Address(raw.strip())
    if not any(address in network for network in NETWORKS):
        raise ValueError("A private IPv4 address is required")
    return str(address)


def route(target, source=None):
    """Read the route selected by the kernel, never force or modify it."""
    args = ["ip", "-4", "route", "get", target]
    if source:
        args += ["from", source]
    try:
        fields = subprocess.run(args, check=True, capture_output=True, text=True, timeout=3).stdout.split()
        interface = fields[fields.index("dev") + 1]
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,15}", interface) or interface == "lo":
            raise ValueError
        local = source or fields[fields.index("src") + 1]
        local = str(ipaddress.IPv4Address(local))
        gateway = fields[fields.index("via") + 1] if "via" in fields else None
        return interface, local, gateway
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        raise WrongPath("Private iPerf3 route could not be verified") from exc


async def verify_route(target, expected=None):
    actual = await asyncio.to_thread(route, target)
    bound = await asyncio.to_thread(route, target, actual[1])
    if actual != bound or expected is not None and actual != expected:
        raise WrongPath("Private iPerf3 route changed")
    return actual


def credentials(hass, target):
    directory = Path(hass.config.path(".netpulse", "iperf3", target))
    key, known = directory / "id_ed25519", directory / "known_hosts"
    try:
        for path, mask in ((key, 0o077), (known, 0o022)):
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode) or mode & mask:
                raise OSError
    except OSError as exc:
        raise IperfError("iPerf3 SSH key or pinned host key missing or unsafe") from exc
    return key, known


def binaries():
    ssh, iperf = shutil.which("ssh"), shutil.which("iperf3")
    if not ssh or not iperf:
        raise IperfError("Home Assistant Core requires ssh and iperf3")
    return ssh, iperf


def ssh_args(ssh, target, key, known, source, command):
    # No local shell, password prompts, agent, forwarding, user SSH settings,
    # proxy or trust-on-first-use. The remote command is generated only here.
    return [ssh, "-4", "-T", "-F", "/dev/null", "-b", source, "-i", str(key),
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
            "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known}",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no",
            "-o", "PreferredAuthentications=publickey", "-o", "ClearAllForwardings=yes",
            "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=1",
            "-o", "LogLevel=ERROR", f"root@{target}", command]


def server_command(target):
    return f"timeout -k 2 {SERVER_TIMEOUT} /usr/bin/iperf3 -s -B {host(target)} -p {PORT} -1 --forceflush"


async def spawn(args):
    try:
        return await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=65536)
    except OSError as exc:
        raise IperfError("iPerf3 process could not start") from exc


async def stop(proc):
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        # Drain buffered stdout so a terminated child cannot stall on pipe backpressure.
        await proc.communicate()


async def read_output(proc, limit=1024 * 1024):
    output = bytearray()
    while chunk := await proc.stdout.read(8192):
        output.extend(chunk)
        if len(output) > limit:
            raise IperfError("iPerf3 output too large")
    await proc.wait()
    return bytes(output)


async def run(args, timeout, failure):
    proc = await spawn(args)
    try:
        async with asyncio.timeout(timeout):
            raw = await read_output(proc)
        if proc.returncode:
            raise IperfError(failure)
        return raw
    finally:
        await stop(proc)


async def prepare(hass, cfg):
    target = host(cfg.get("iperf_host", ""))
    ssh, iperf = await asyncio.to_thread(binaries)
    key, known = await asyncio.to_thread(credentials, hass, target)
    path = await verify_route(target)
    raw = await run(ssh_args(ssh, target, key, known, path[1], CHECK), 10,
                    "iPerf3 SSH authentication, host key or remote command failed")
    if not re.search(rb"(?m)^iperf 3\.\d+", raw):
        raise IperfError("Remote iPerf3 version unavailable")
    await verify_route(target, path)
    local = await run([iperf, "--version"], 5, "Local iPerf3 version unavailable")
    if not re.search(rb"(?m)^iperf 3\.\d+", local):
        raise IperfError("Local iPerf3 version unavailable")
    return target, ssh, iperf, key, known, path


async def validate(hass, cfg):
    """Read-only SSH authentication, route and client/server binary check."""
    await prepare(hass, cfg)


def parse(raw, target, reverse):
    try:
        data = json.loads(raw)
        start = data["start"]
        params = start["test_start"]
        if (data.get("error") or params["protocol"] != "TCP" or params["num_streams"] != STREAMS
                or params["duration"] != SECONDS or bool(params["reverse"]) != reverse
                or len(start["connected"]) != STREAMS or any(c["remote_host"] != target or c["remote_port"] != PORT
                                                 for c in start["connected"])):
            raise ValueError
        end = data["end"]
        received, sent = end["sum_received"], end["sum_sent"]
        rate, elapsed, count = received["bits_per_second"], received["seconds"], received["bytes"]
        retries = sent["retransmits"]
        if (type(rate) not in (int, float) or not math.isfinite(rate) or rate <= 0
                or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or not 9 <= elapsed <= 15
                or type(count) is not int or count <= 0 or type(retries) is not int or retries < 0
                or abs(rate - count * 8 / elapsed) > rate * 0.02):
            raise ValueError
        return round(rate / 1e6, 2), count, retries
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise IperfError("Invalid or incomplete iPerf3 result") from exc


async def direction(target, ssh, iperf, key, known, path, reverse):
    interface, source, _ = path
    await verify_route(target, path)
    server = await spawn(ssh_args(ssh, target, key, known, source, server_command(target)))
    try:
        async with asyncio.timeout(12):
            for _ in range(12):
                line = await server.stdout.readline()
                if not line:
                    raise IperfError("Remote iPerf3 server failed to start")
                if re.search(rb"Server listening on 5201(?:\s|$)", line):
                    break
            else:
                raise IperfError("Remote iPerf3 server not ready")
        await verify_route(target, path)
        args = [iperf, "-4", "-c", target, "-p", str(PORT), "-t", str(SECONDS), "-P", str(STREAMS),
                "-B", source, "--bind-dev", interface, "-J"]
        if reverse:
            args.append("-R")
        raw = await run(args, 24, "iPerf3 transfer failed")
        async with asyncio.timeout(6):
            await read_output(server)
        if server.returncode:
            raise IperfError("Remote iPerf3 server did not finish cleanly")
        await verify_route(target, path)
        return parse(raw, target, reverse)
    finally:
        # The remote timeout also bounds a child if SSH disconnects or HA stops.
        await stop(server)


async def measure(hass, cfg, guard, diagnostic):
    started = monotonic()
    async with asyncio.timeout(TIMEOUT):
        guard()
        diagnostic.update(stage="iperf3_ssh", test_backend=BACKEND)
        target, ssh, iperf, key, known, path = await prepare(hass, cfg)
        diagnostic["stage"] = "iperf3_ping"
        metrics = await probes(path[0], target, path[1])
        # Probe errors can contain private OS text; retain only the fixed method.
        metrics.pop("probe_error", None)
        guard()
        diagnostic["stage"] = "iperf3_upload"
        upload, up_bytes, up_retries = await direction(target, ssh, iperf, key, known, path, False)
        guard()
        diagnostic["stage"] = "iperf3_download"
        download, down_bytes, down_retries = await direction(target, ssh, iperf, key, known, path, True)
        guard()
        return dict(metrics, download=download, upload=upload, download_bytes=down_bytes,
                    upload_bytes=up_bytes, download_retries=down_retries, upload_retries=up_retries,
                    download_streams=STREAMS, upload_streams=STREAMS, window_seconds=SECONDS,
                    data_used=round((up_bytes + down_bytes) / 1e6, 3), duration=round(monotonic()-started, 2),
                    quality="complete", method=BACKEND, aggregation="receiver_throughput",
                    route_interface=path[0], test_server="Private iPerf3", provider="Private VPN")
