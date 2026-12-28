"""Run an authenticated upstream LibreSpeed release without a shell or telemetry."""

import asyncio
import hashlib
import io
import json
import math
import os
import platform
import socket
import tarfile
import tempfile
from pathlib import Path

import aiohttp
from yarl import URL

from .routing import check_gateway, WrongPath
from .librespeed import WINDOW, LANES

VERSION = "1.0.15"
RELEASE = f"https://github.com/librespeed/speedtest-cli/releases/download/v{VERSION}"
# Upstream archive and extracted executable SHA256, respectively.
PINS = {
    "x86_64": ("amd64",
               "78c94e6e9cdd69bc4c3fb393ef12a132363a0e9b3f725c5cfd193de5b66e11de",
               "acb26b953ded829fb0752033f3a15a23a18fa733b537a351b7b3d3d6ff273b23"),
    "aarch64": ("arm64",
                "ebba182d9bc9cda28f2e1c3be829d71acd2440d4794b7aa7998ce4e40e8a2f0f",
                "07b8e4151c7ed1de637195ef1a524ec0cc21595b3c08a336367feee660922ba6"),
}


class CLIError(Exception):
    """Only fixed messages may be exposed to Home Assistant."""


def verify(path, digest):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def install(path, data, archive_hash, binary_hash):
    if hashlib.sha256(data).hexdigest() != archive_hash:
        raise CLIError("CLI archive checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        binary = archive.extractfile("librespeed-cli").read()
    if hashlib.sha256(binary).hexdigest() != binary_hash:
        raise CLIError("CLI executable checksum mismatch")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / path.name
        target.write_bytes(binary)
        target.chmod(0o700)
        os.replace(target, path)


async def executable(client, cache):
    pin = PINS.get(platform.machine())
    if not pin or platform.system() != "Linux":
        raise CLIError("CLI requires Linux ARM64 or x86-64")
    arch, archive_hash, digest = pin
    path = Path(cache) / "librespeed-cli"
    if not await asyncio.to_thread(verify, path, digest):
        url = f"{RELEASE}/librespeed-cli_{VERSION}_linux_{arch}.tar.gz"
        data = bytearray()
        async with client.get(url, timeout=aiohttp.ClientTimeout(total=90)) as response:
            async for chunk in response.content.iter_chunked(131072):
                data.extend(chunk)
                if len(data) > 8 * 1024**2:
                    raise CLIError("Unexpected CLI archive size")
        await asyncio.to_thread(install, path, data, archive_hash, digest)
    return path


async def validate_path(cfg, server):
    # The CLI accepts --source OR --interface. Check the actual unforced
    # source route rather than assuming it agrees with a forced oif lookup.
    source, gateway = cfg.get("source_ip"), cfg.get("gateway")
    if not source and not gateway:
        return
    url = URL(server)
    answers = await asyncio.get_running_loop().getaddrinfo(
        url.host, url.port, family=socket.AF_INET, type=socket.SOCK_STREAM
    )
    if not answers:
        raise WrongPath("No server IPv4")
    for address in {item[4][0] for item in answers}:
        await asyncio.to_thread(check_gateway, cfg["interface"], address,
                                source, gateway, force_interface=not source)


def parse(data, server, key):
    try:
        [row] = json.loads(data)
        if row["server"]["url"].rstrip("/") != server.rstrip("/"):
            raise CLIError("Unexpected CLI server")
        speed = row[key]
        count = row["bytes_received" if key == "download" else "bytes_sent"]
        if (type(speed) not in (int, float) or not math.isfinite(speed) or speed <= 0
                or type(count) is not int or count <= 0):
            raise CLIError("CLI returned no usable measurement")
        return speed, count
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise CLIError("Invalid CLI report") from exc


async def run(path, cfg, server, key, guard, result):
    await validate_path(cfg, server)
    guard()
    bind = ("--source", cfg["source_ip"]) if cfg.get("source_ip") else ("--interface", cfg["interface"])
    args = [str(path), "--json", "--local-json", "-", "--server", "1",
            "--ipv4", "--no-icmp", "--secure", "--duration", str(WINDOW),
            "--concurrent", str(LANES), *bind,
            "--no-upload" if key == "download" else "--no-download"]
    spec = json.dumps([dict(id=1, name="NetPulse", server=server.rstrip("/") + "/",
                            dlURL="garbage.php", ulURL="empty.php",
                            pingURL="empty.php", getIpURL="getIP.php")]).encode()
    pipe = asyncio.subprocess.PIPE
    process = await asyncio.create_subprocess_exec(
        *args, stdin=pipe, stdout=pipe, stderr=pipe, env={}
    )
    task = asyncio.create_task(process.communicate(spec))
    try:
        async with asyncio.timeout(90):
            while not task.done():
                await asyncio.wait([task], timeout=.5)
                guard()
            data, err = task.result()
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await asyncio.gather(task, return_exceptions=True)
        await process.wait()
    if process.returncode:
        if b"429" in err and (b"HTTP" in err or b"Too Many Requests" in err):
            raise aiohttp.ClientResponseError(None, (), status=429)
        raise CLIError("LibreSpeed CLI failed")
    speed, count = parse(data, server, key)
    await validate_path(cfg, server)
    result.update({key: speed, key + "_bytes": count, key + "_streams": LANES,
                   key + "_quality": "complete", key + "_budget_limited": False})
