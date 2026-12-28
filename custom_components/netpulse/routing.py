"""Opt-in IPv4 route validation. Never change host routes."""

import asyncio
import ipaddress
import socket
import subprocess

from aiohttp.resolver import ThreadedResolver


class WrongPath(Exception):
    """The configured network path could not be verified."""


# Explicit private networks rather than is_private, which includes reserved IPs.
PRIVATE = tuple(map(ipaddress.IPv4Network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
)))
PATH_KEYS = ("source_ip", "gateway", "expected_ip")


def ipv4(raw, *, public=False):
    address = ipaddress.IPv4Address(raw.strip())
    if address.is_multicast or not (
        address.is_global or (not public and any(address in net for net in PRIVATE))
    ):
        raise ValueError("Invalid unicast IPv4 address")
    return str(address)


def path_identity(cfg):
    """Keep the original on-disk signature exactly for unmodified entries."""
    values = [cfg.get(key) or None for key in PATH_KEYS]
    return values if any(values) else []


def check_gateway(interface, destination, source_ip, gateway, *, force_interface=True):
    """Read the actual host's policy route (no elevated permissions or writes)."""
    cmd = ["ip", "-4", "route", "get", str(ipaddress.IPv4Address(destination))]
    if source_ip:
        cmd.extend(("from", source_ip))
    if force_interface:
        cmd.extend(("oif", interface))
    try:
        # iproute2 and BusyBox both provide the text route lookup.
        result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=3)
        tokens = result.stdout.split()
        if (
            (gateway and tokens[tokens.index("via") + 1] != gateway)
            or tokens[tokens.index("dev") + 1] != interface
        ):
            raise WrongPath("Gateway mismatch")
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        raise WrongPath("Gateway could not be verified") from exc


class GatewayResolver(ThreadedResolver):
    """Check all actual resolved TCP destinations before connecting."""

    def __init__(self, interface, source_ip, gateway):
        super().__init__()
        self.interface = interface
        self.source_ip = source_ip
        self.gateway = gateway

    async def resolve(self, host, port=0, family=socket.AF_INET):
        addresses = await super().resolve(host, port, family)
        for address in addresses:
            await asyncio.to_thread(
                check_gateway, self.interface, address["host"],
                self.source_ip, self.gateway,
            )
        return addresses


def exit_target(raw):
    """Accept an exact public IPv4 or an ASCII DNS hostname, never a URL."""
    name = raw.strip().lower()
    try:
        return ipv4(name, public=True)
    except ValueError:
        pass
    name = name.removesuffix(".")
    labels = name.split(".")
    if (not name.isascii() or len(name) > 253 or len(labels) < 2
            or not any(c.isalpha() for c in labels[-1])
            or any(not 1 <= len(label) <= 63 or label.startswith("-")
                   or label.endswith("-") or not label.replace("-", "").isalnum()
                   for label in labels)):
        raise ValueError("Invalid public IPv4 or DNS name")
    return name


async def resolve_exit(raw):
    """Pin one unambiguous exit for this run, including all rechecks."""
    name = exit_target(raw)
    try:
        return ipv4(name, public=True)
    except ValueError:
        pass
    try:
        async with asyncio.timeout(5):
            answers = await asyncio.get_running_loop().getaddrinfo(
                name + ".", None, family=socket.AF_INET, type=socket.SOCK_STREAM
            )
        addresses = {ipv4(item[4][0], public=True) for item in answers}
    except (OSError, TimeoutError, ValueError) as exc:
        raise WrongPath("Cannot resolve public VPN IPv4") from exc
    if len(addresses) != 1:
        raise WrongPath("Expected one public VPN IPv4")
    return addresses.pop()
