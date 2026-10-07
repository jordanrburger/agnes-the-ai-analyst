"""A deterministic stand-in for DNS in the SSO tests: the issuer guard
resolves the admin-entered host, and a test must not depend on what the
runner's resolver answers for an example domain."""

from __future__ import annotations

import ipaddress
import socket

PUBLIC_ADDRESS = "93.184.216.34"
PRIVATE_ADDRESS = "10.0.0.5"


def fake_getaddrinfo(host, port, *args, **kwargs):
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost":
            address = ipaddress.ip_address("127.0.0.1")
        else:
            address = ipaddress.ip_address(PRIVATE_ADDRESS if host.endswith(".internal") else PUBLIC_ADDRESS)
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (str(address), port))]


def install_fake_dns(monkeypatch) -> None:
    monkeypatch.setattr("src.net.ssrf_safe_client.socket.getaddrinfo", fake_getaddrinfo)
