from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import sys
import time
from urllib.parse import urlsplit

from services.egress_proxy.authz import Decision, decide
from services.egress_proxy.proxy import EgressProxy

logger = logging.getLogger("step_egress_proxy")

STEP_PORTS = frozenset({80, 443})
LISTEN_PORT = 3128
READY_LINE = "step egress proxy ready"
OPENING_TIMEOUT = 15.0
MAX_HELLO_BYTES = 64 * 1024
MAX_RECORD_BYTES = 16384 + 2048
TLS_HANDSHAKE = 0x16
CLIENT_HELLO = 0x01
SERVER_NAME_EXTENSION = 0x0000
HOST_NAME = 0x00
_HOST_HEADER_FORBIDDEN = frozenset("@/?#\\ \t")


def normal_host(host: str) -> str:
    return host.strip().strip("[]").rstrip(".").lower()


def is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(normal_host(host))
    except ValueError:
        return False
    return True


def _take(data: bytes, pos: int, size: int) -> tuple[bytes, int]:
    if pos + size > len(data):
        raise ValueError("the TLS ClientHello is cut short")
    return data[pos : pos + size], pos + size


def _number(data: bytes, pos: int, size: int) -> tuple[int, int]:
    raw, pos = _take(data, pos, size)
    return int.from_bytes(raw, "big"), pos


def server_name(message: bytes) -> str | None:
    kind, pos = _number(message, 0, 1)
    length, pos = _number(message, pos, 3)
    if kind != CLIENT_HELLO or length != len(message) - 4:
        raise ValueError("the tunnel does not open with a TLS ClientHello")
    _version_and_random, pos = _take(message, pos, 34)
    for size in (1, 2, 1):
        skip, pos = _number(message, pos, size)
        _skipped, pos = _take(message, pos, skip)
    if pos == len(message):
        return None
    total, pos = _number(message, pos, 2)
    extensions, _end = _take(message, pos, total)
    pos = 0
    while pos < len(extensions):
        kind, pos = _number(extensions, pos, 2)
        size, pos = _number(extensions, pos, 2)
        body, pos = _take(extensions, pos, size)
        if kind != SERVER_NAME_EXTENSION:
            continue
        names_size, at = _number(body, 0, 2)
        names, _end = _take(body, at, names_size)
        at = 0
        while at < len(names):
            name_type, at = _number(names, at, 1)
            name_size, at = _number(names, at, 2)
            name, at = _take(names, at, name_size)
            if name_type == HOST_NAME:
                return normal_host(name.decode("ascii"))
        raise ValueError("the TLS server name extension names no host")
    return None


async def read_client_hello(reader: asyncio.StreamReader, header: bytes) -> tuple[bytes, bytes]:
    raw = bytearray()
    message = bytearray()
    while True:
        size = int.from_bytes(header[3:5], "big")
        if header[0] != TLS_HANDSHAKE or not 0 < size <= MAX_RECORD_BYTES:
            raise ValueError("the tunnel does not open with a TLS handshake")
        body = await reader.readexactly(size)
        raw += header + body
        message += body
        if len(raw) > MAX_HELLO_BYTES:
            raise ValueError("the TLS ClientHello is too large")
        if len(message) >= 4:
            need = 4 + int.from_bytes(message[1:4], "big")
            if need > MAX_HELLO_BYTES:
                raise ValueError("the TLS ClientHello is too large")
            if len(message) >= need:
                return bytes(raw), bytes(message[:need])
        header = await reader.readexactly(5)


def host_header_refusal(host: str, port: int, head: bytes) -> str | None:
    values = []
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"host":
            values.append(value.strip().decode("latin-1"))
    if len(values) != 1:
        return "a request through a workflow step's network carries exactly one Host header"
    text = values[0]
    try:
        parts = urlsplit(f"//{text}")
        named, named_port = parts.hostname, parts.port
    except ValueError:
        named, named_port = None, None
    if (
        not named
        or _HOST_HEADER_FORBIDDEN & set(text)
        or normal_host(named) != normal_host(host)
        or named_port not in (None, port)
    ):
        return f"the Host header {text!r} does not name {host}"
    return None


class StepEgressProxy(EgressProxy):
    def __init__(
        self,
        allow_hosts: list[str],
        *,
        expires_at: float,
        agnes_host: str = "",
        agnes_port: int = 0,
        client_networks: list[str] | None = None,
        resolver=None,
        clock=time.time,
    ) -> None:
        super().__init__(allow_hosts, block_private=True, resolver=resolver)
        self._expires_at = expires_at
        self._agnes = (agnes_host.strip().rstrip(".").lower(), agnes_port) if agnes_host and agnes_port else None
        self._clients = (
            None if client_networks is None else [ipaddress.ip_network(n, strict=False) for n in client_networks]
        )
        self._resolver = resolver
        self._clock = clock
        self._writers: set[asyncio.StreamWriter] = set()

    def expired(self) -> bool:
        return self._clock() >= self._expires_at

    def is_agnes(self, host: str, port: int) -> bool:
        return self._agnes is not None and (host.strip().rstrip(".").lower(), port) == self._agnes

    def client_allowed(self, writer: asyncio.StreamWriter) -> bool:
        if self._clients is None:
            return True
        peer = writer.get_extra_info("peername")
        try:
            address = ipaddress.ip_address(peer[0])
        except (TypeError, IndexError, ValueError):
            return False
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address in network for network in self._clients)

    def decide_step(self, host: str, port: int) -> Decision:
        if self.expired():
            return Decision(False, "the network lease of this workflow step has ended")
        if self._agnes is not None and self.is_agnes(host, port):
            return self._vet(host, port, [self._agnes[0]], block_private=False)
        if port not in STEP_PORTS:
            return Decision(False, f"port {port} is not open to workflow steps")
        return self._vet(host, port, self._allow_hosts, block_private=True)

    def _vet(self, host: str, port: int, hosts: list[str], *, block_private: bool) -> Decision:
        if self._resolver is not None:
            return decide(host, port, hosts, block_private=block_private, resolver=self._resolver)
        return decide(host, port, hosts, block_private=block_private)

    async def _decide_off_loop(self, host: str, port: int) -> Decision:
        return await asyncio.to_thread(self.decide_step, host, port)

    def _request_refusal(self, host: str, port: int, head: bytes) -> str | None:
        return host_header_refusal(host, port, head)

    async def _tunnel_opening(self, host: str, port: int, reader: asyncio.StreamReader) -> bytes | None:
        try:
            return await asyncio.wait_for(self._checked_opening(host, port, reader), OPENING_TIMEOUT)
        except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError) as exc:
            logger.info("egress DENY %s:%s — %s", host, port, str(exc) or type(exc).__name__)
            return None

    async def _checked_opening(self, host: str, port: int, reader: asyncio.StreamReader) -> bytes:
        header = await reader.readexactly(5)
        if header[0] == TLS_HANDSHAKE:
            raw, message = await read_client_hello(reader, header)
            named = server_name(message)
            expected = None if is_address(host) else normal_host(host)
            if named != expected:
                raise ValueError(f"the TLS server name {named or '(none)'} does not name {host}")
            return raw
        if not self.is_agnes(host, port):
            raise ValueError("a tunnel to a website carries TLS only")
        head = header + await reader.readuntil(b"\r\n\r\n")
        refusal = host_header_refusal(host, port, head)
        if refusal is not None:
            raise ValueError(refusal)
        return head

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.expired() or not self.client_allowed(writer):
            writer.close()
            return
        self._writers.add(writer)
        try:
            await super().handle(reader, writer)
        finally:
            self._writers.discard(writer)

    def close_all(self) -> None:
        for writer in list(self._writers):
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
        self._writers.clear()


async def serve_until_expiry(proxy: StepEgressProxy, *, host: str = "0.0.0.0", port: int = LISTEN_PORT) -> None:
    server = await asyncio.start_server(proxy.handle, host, port)
    print(READY_LINE, flush=True)
    async with server:
        remaining = proxy._expires_at - proxy._clock()
        if remaining > 0:
            await asyncio.sleep(remaining)
        server.close()
        proxy.close_all()
    logger.info("step egress proxy lease ended")


def config_from_env(environ: dict[str, str]) -> dict:
    hosts = json.loads(environ.get("STEP_EGRESS_HOSTS") or "[]")
    if not isinstance(hosts, list) or not all(isinstance(h, str) for h in hosts):
        raise ValueError("STEP_EGRESS_HOSTS must be a JSON list of hostnames")
    networks = json.loads(environ.get("STEP_EGRESS_CLIENT_NETWORKS") or "[]")
    if not isinstance(networks, list) or not networks or not all(isinstance(n, str) for n in networks):
        raise ValueError("STEP_EGRESS_CLIENT_NETWORKS must be a JSON list of the step network's subnets")
    for network in networks:
        ipaddress.ip_network(network, strict=False)
    expires_at = float(environ["STEP_EGRESS_EXPIRES_AT"])
    agnes_host = environ.get("STEP_EGRESS_AGNES_HOST", "")
    agnes_port = int(environ.get("STEP_EGRESS_AGNES_PORT") or 0)
    return {
        "allow_hosts": hosts,
        "expires_at": expires_at,
        "agnes_host": agnes_host,
        "agnes_port": agnes_port,
        "client_networks": networks,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        config = config_from_env(dict(os.environ))
    except (KeyError, ValueError) as exc:
        logger.error("step egress proxy refused to start: %s", exc)
        sys.exit(2)
    proxy = StepEgressProxy(**config)
    logger.info(
        "step egress proxy: hosts %s, agnes %s:%s, clients %s, lease ends at %s",
        ", ".join(config["allow_hosts"]) or "<none>",
        config["agnes_host"] or "-",
        config["agnes_port"] or "-",
        ", ".join(config["client_networks"]),
        int(config["expires_at"]),
    )
    asyncio.run(serve_until_expiry(proxy))
