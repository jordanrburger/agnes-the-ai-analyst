from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from services.egress_proxy.authz import decide

VIEWPORT_PRESETS: dict[str, tuple[int, int]] = {
    "desktop": (1280, 800),
    "tablet": (768, 1024),
    "phone": (390, 844),
}
_SIZE_RE = re.compile(r"^(\d{3,4})x(\d{3,4})$")
_MAX_URL_CHARS = 2048
_PROBE_ADDRESS = "93.184.216.34"
EGRESS_MODES = ("none", "allowlist", "open")


class RenderRefused(Exception):
    def __init__(self, status: int, code: str, message: str = "") -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class EgressPlan:
    allow_hosts: tuple[str, ...]
    block_private: bool
    allow_ports: tuple[int, ...] | None = None


def parse_viewports(values: list[str] | None, *, limit: int) -> list[dict[str, Any]]:
    names = [str(v).strip().lower() for v in (values or ["desktop", "phone"]) if str(v).strip()]
    if not names:
        names = ["desktop", "phone"]
    if len(names) > limit:
        raise RenderRefused(422, "too_many_viewports", f"at most {limit} viewports")
    out: list[dict[str, Any]] = []
    for name in dict.fromkeys(names):
        if name in VIEWPORT_PRESETS:
            width, height = VIEWPORT_PRESETS[name]
        else:
            match = _SIZE_RE.match(name)
            if not match:
                raise RenderRefused(422, "invalid_viewport", "use desktop, tablet, phone or WIDTHxHEIGHT")
            width, height = int(match.group(1)), int(match.group(2))
            if not (240 <= width <= 3840 and 240 <= height <= 2400):
                raise RenderRefused(422, "invalid_viewport", "width 240-3840, height 240-2400")
        out.append({"label": name, "width": width, "height": height})
    return out


def sandbox_egress_policy() -> tuple[str, list[str]]:
    from app.instance_config import get_value

    chat = get_value("chat", default=None)
    section = chat if isinstance(chat, dict) else {}
    mode = str(section.get("docker_egress_mode") or "none").strip().lower()
    if mode not in EGRESS_MODES:
        mode = "none"
    hosts = section.get("docker_egress_allow_hosts") or []
    allow = [str(h).strip() for h in hosts if isinstance(h, str) and str(h).strip()] if isinstance(hosts, list) else []
    return mode, allow


def _probe_resolver(host: str, port: int) -> list[tuple]:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (_PROBE_ADDRESS, port))]
    family = socket.AF_INET6 if literal.version == 6 else socket.AF_INET
    return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (str(literal), port))]


def validate_url(url: str) -> tuple[str, str, int]:
    raw = str(url or "").strip()
    if not raw or len(raw) > _MAX_URL_CHARS:
        raise RenderRefused(422, "invalid_url", "an http or https URL up to 2048 characters")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise RenderRefused(422, "invalid_url", "the URL does not parse") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RenderRefused(422, "invalid_url", "only http and https URLs")
    if parts.username or parts.password:
        raise RenderRefused(422, "invalid_url", "credentials in the URL are not allowed")
    host = parts.hostname.rstrip(".").lower()
    return raw, host, port or (443 if parts.scheme == "https" else 80)


def _internal_name(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host == "localhost" or host.endswith((".localhost", ".internal", ".local"))
    return False


def plan_for_url(url: str) -> EgressPlan:
    _raw, host, port = validate_url(url)
    mode, allow = sandbox_egress_policy()
    if mode == "none":
        raise RenderRefused(
            403,
            "render_url_not_allowed",
            "sandbox egress is off on this instance (chat.docker_egress_mode: none); only artifact versions render",
        )
    if _internal_name(host):
        raise RenderRefused(403, "render_host_not_allowed", f"host {host!r} is an internal name")
    hosts = ("*",) if mode == "open" else tuple(allow)
    verdict = decide(host, port, hosts, block_private=True, resolver=_probe_resolver)
    if not verdict.allowed:
        raise RenderRefused(403, "render_host_not_allowed", verdict.reason)
    return EgressPlan(allow_hosts=hosts, block_private=True)


def plan_for_reader(reader_origin: str) -> EgressPlan:
    parts = urlsplit(reader_origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RenderRefused(409, "render_reader_unavailable", "artifacts have no reader host on this instance")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return EgressPlan(allow_hosts=(parts.hostname.lower(),), block_private=False, allow_ports=(port,))


def plan_for_app(app_origin: str) -> EgressPlan:
    refused = RenderRefused(409, "render_app_origin_unavailable", "hosted apps have no subdomain origin here")
    try:
        parts = urlsplit(app_origin)
        port = parts.port or 443
    except ValueError:
        raise refused from None
    host = (parts.hostname or "").rstrip(".").lower()
    if (
        parts.scheme != "https"
        or not host
        or "*" in host
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise refused
    return EgressPlan(allow_hosts=(host,), block_private=False, allow_ports=(port,))
