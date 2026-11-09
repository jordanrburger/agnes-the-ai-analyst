"""Blackhole the cloud metadata addresses inside one chat sandbox's network namespace.

apps-runner runs this file with the sandbox image's ``python3`` in a short-lived
container that shares the sandbox's network namespace and holds only
``NET_ADMIN``. It installs a blackhole route for every metadata address over
netlink (stdlib only, the sandbox image has no ``iproute2``), then proves that
a TCP connection to each address fails. The sandbox itself has no
``NET_ADMIN``, so it cannot remove the routes. The verdict is the exit code,
so the caller never depends on the container's logging driver.
"""

from __future__ import annotations

import os
import socket
import struct
import sys

METADATA_ADDRESSES = ("169.254.169.254", "fd00:ec2::254", "fd20:ce::254")
METADATA_PORT = 80
CONNECT_TIMEOUT_SECONDS = 2.0

EXIT_BLOCKED = 0
EXIT_ROUTE_FAILED = 2
EXIT_REACHABLE = 3

_AF_NETLINK = 16
_NETLINK_ROUTE = 0
_NLMSG_ERROR = 2
_RTM_NEWROUTE = 24
_NLM_F_REQUEST = 0x1
_NLM_F_ACK = 0x4
_NLM_F_REPLACE = 0x100
_NLM_F_CREATE = 0x400
_RT_TABLE_MAIN = 254
_RTPROT_STATIC = 4
_RT_SCOPE_UNIVERSE = 0
_RTN_BLACKHOLE = 6
_RTA_DST = 1
_RTA_TABLE = 15
_IPV6_DISABLED = "/proc/sys/net/ipv6/conf/all/disable_ipv6"


def family_of(address: str) -> int:
    return socket.AF_INET6 if ":" in address else socket.AF_INET


def blackhole_route_message(address: str, sequence: int) -> bytes:
    family = family_of(address)
    destination = socket.inet_pton(family, address)
    route = struct.pack(
        "=BBBBBBBBI",
        family,
        len(destination) * 8,
        0,
        0,
        _RT_TABLE_MAIN,
        _RTPROT_STATIC,
        _RT_SCOPE_UNIVERSE,
        _RTN_BLACKHOLE,
        0,
    )
    attributes = struct.pack("=HH", 4 + len(destination), _RTA_DST) + destination
    attributes += struct.pack("=HHI", 8, _RTA_TABLE, _RT_TABLE_MAIN)
    body = route + attributes
    flags = _NLM_F_REQUEST | _NLM_F_ACK | _NLM_F_CREATE | _NLM_F_REPLACE
    return struct.pack("=IHHII", 16 + len(body), _RTM_NEWROUTE, flags, sequence, 0) + body


def netlink_error_code(reply: bytes, sequence: int) -> int:
    if len(reply) < 20:
        raise OSError("short netlink reply")
    _, kind, _, reply_sequence, _ = struct.unpack("=IHHII", reply[:16])
    if kind != _NLMSG_ERROR or reply_sequence != sequence:
        raise OSError(f"unexpected netlink reply type {kind}")
    return -struct.unpack("=i", reply[16:20])[0]


def add_blackhole_route(address: str, sequence: int) -> None:
    with socket.socket(_AF_NETLINK, socket.SOCK_RAW, _NETLINK_ROUTE) as sock:
        sock.bind((0, 0))
        sock.send(blackhole_route_message(address, sequence))
        code = netlink_error_code(sock.recv(65536), sequence)
    if code:
        raise OSError(code, f"blackhole route for {address}: {os.strerror(code)}")


def ipv6_disabled() -> bool:
    try:
        with open(_IPV6_DISABLED) as handle:
            return handle.read().strip() == "1"
    except OSError:
        return True


def connects(address: str) -> bool:
    try:
        with socket.socket(family_of(address), socket.SOCK_STREAM) as sock:
            sock.settimeout(CONNECT_TIMEOUT_SECONDS)
            sock.connect((address, METADATA_PORT))
    except OSError:
        return False
    return True


def main() -> int:
    no_ipv6 = ipv6_disabled()
    for sequence, address in enumerate(METADATA_ADDRESSES, start=1):
        if family_of(address) == socket.AF_INET6 and no_ipv6:
            continue
        try:
            add_blackhole_route(address, sequence)
        except OSError as exc:
            print(exc, file=sys.stderr)
            return EXIT_ROUTE_FAILED
    if any(connects(address) for address in METADATA_ADDRESSES):
        return EXIT_REACHABLE
    return EXIT_BLOCKED


if __name__ == "__main__":
    sys.exit(main())
