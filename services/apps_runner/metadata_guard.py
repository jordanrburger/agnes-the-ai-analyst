from __future__ import annotations

import os
import socket
import struct
import sys
import time

METADATA_ADDRESSES = ("169.254.169.254", "fd00:ec2::254", "fd20:ce::254")
METADATA_PORT = 80
CONNECT_TIMEOUT_SECONDS = 2.0
GATE_ADDRESS = "\0agnes-metadata-guard"
GATE_WAIT_SECONDS = 30.0
GATE_RETRY_SECONDS = 0.1
GATE_TOKEN = b"routes-installed"

EXIT_BLOCKED = 0
EXIT_ROUTE_FAILED = 2
EXIT_REACHABLE = 3
EXIT_GATE_FAILED = 4
EXIT_USAGE = 64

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


def release_gate() -> None:
    deadline = time.monotonic() + GATE_WAIT_SECONDS
    while True:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.connect(GATE_ADDRESS)
                sock.sendall(GATE_TOKEN)
                return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(GATE_RETRY_SECONDS)


def guard() -> int:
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
    try:
        release_gate()
    except OSError as exc:
        print(f"gate: {exc}", file=sys.stderr)
        return EXIT_GATE_FAILED
    return EXIT_BLOCKED


def peer_uid(conn: socket.socket) -> int:
    credentials = conn.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED", 17), struct.calcsize("3i"))
    return struct.unpack("3i", credentials)[1]


def gate(argv: list[str]) -> int:
    if not argv:
        return EXIT_USAGE
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(GATE_ADDRESS)
        listener.listen(1)
        listener.settimeout(GATE_WAIT_SECONDS)
        deadline = time.monotonic() + GATE_WAIT_SECONDS
        released = False
        while not released and time.monotonic() < deadline:
            try:
                conn, _ = listener.accept()
            except OSError:
                break
            with conn:
                conn.settimeout(GATE_WAIT_SECONDS)
                try:
                    released = peer_uid(conn) == 0 and conn.recv(len(GATE_TOKEN)) == GATE_TOKEN
                except OSError:
                    released = False
    if not released:
        print("metadata guard did not release the sandbox", file=sys.stderr)
        return EXIT_GATE_FAILED
    os.execvp(argv[0], argv)


def main(argv: list[str]) -> int:
    if argv[:1] == ["guard"]:
        return guard()
    if argv[:1] == ["gate"]:
        return gate(argv[1:])
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
