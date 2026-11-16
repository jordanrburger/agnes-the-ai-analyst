from __future__ import annotations

import hashlib
import http.cookiejar
import json
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urljoin

import httpcore
import httpx

from src.net import ssrf_safe_client as guard

FETCH = "web.fetch"
SWITCH = "workflow_web_reads"
SOURCE_KIND = "web"
BINDING_KIND = "web_domain"
POLICY_REVISION = 2

MAX_URLS = 5
MAX_DOMAINS = 10
MAX_URL_CHARS = 2048
MAX_REDIRECTS = 5
MAX_BODY_BYTES = 2 * 1024 * 1024
PER_URL_SECONDS = 10.0
CALL_SECONDS = 60.0
MAX_TEXT_CHARS = 20000
MAX_HTML_CHARS = 256 * 1024
PARSE_CHUNK_CHARS = 16 * 1024
CHUNK_TIMEOUT_SECONDS = 2.0
MAX_TITLE_CHARS = 300
MAX_LINKS = 50
MAX_LINK_TEXT_CHARS = 200
MAX_ANCHORS_SEEN = 2000
MAX_OUTPUT_BYTES = 120 * 1024
RUN_URL_BUDGET = 50
USER_AGENT = "Agnes-Workflow/1 (+web.fetch)"
ALLOWED_CONTENT_TYPES = frozenset({"text/html", "text/plain", "application/json"})
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

PERMANENT_CODES = frozenset(
    {
        "url_refused",
        "url_too_long",
        "url_scheme",
        "url_userinfo",
        "url_ip_literal",
        "url_port",
        "url_host",
        "domain_not_allowed",
        "redirect_refused",
        "redirect_invalid",
        "too_many_redirects",
        "address_refused",
        "unsupported_content_type",
        "compressed_body",
        "too_large",
        "parse_error",
        "call_deadline",
    }
)
TRANSIENT_STATUSES = frozenset({408, 425, 429})

_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_LINK_REFERENCE = re.compile(r"^\$([a-z][a-z0-9_]*)\.output\.results\[\d+\]\.links\[\d+\]\.url$")
_PATH_SAFE = "/?&=%:@!$'()*+,;~-._[]"
_SKIPPED_CONTENT = frozenset({"script", "style", "noscript", "template", "iframe", "object", "svg", "math"})
_BLOCKS = frozenset(
    [
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "header",
        "footer",
        "ul",
        "ol",
        "table",
        "blockquote",
        "pre",
        "hr",
        "nav",
        "main",
        "aside",
        "dd",
        "dt",
    ]
)


class UrlRefused(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class _Failed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def web_disclosure_pairs() -> frozenset[tuple[str, str]]:
    from src.workflows import step_network

    if not enabled() and not step_network.enabled():
        return frozenset()
    from app.switches import switch_value
    from src.workflows import contracts as contract_registry

    destinations = {"artifact"}
    if switch_value(contract_registry.EMAIL_SWITCH):
        destinations.add("email")
    return frozenset((SOURCE_KIND, destination) for destination in destinations)


def canonical_host(raw: Any, *, allow_unicode: bool) -> str | None:
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        return None
    host = raw
    if not host.isascii():
        if not allow_unicode:
            return None
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    host = host.lower()
    if len(host) > 253:
        return None
    labels = host.split(".")
    if len(labels) < 2 or not all(_LABEL.match(label) for label in labels):
        return None
    if labels[-1].isdigit():
        return None
    try:
        socket.inet_aton(host)
    except OSError:
        return host
    return None


def binding_problem(value: Any) -> str | None:
    if isinstance(value, str) and "*" in value:
        return "a web_domain binding names one exact host; wildcards are not supported, list each host (example.com and www.example.com)"
    if not isinstance(value, str) or canonical_host(value, allow_unicode=False) != value:
        return "a web_domain binding is a lowercase host name such as example.com, without port or path"
    return None


def host_in_scope(host: str, scope: Iterable[str]) -> bool:
    return host in set(scope)


def check_url(raw: Any) -> tuple[str, str]:
    if not isinstance(raw, str) or not raw:
        raise UrlRefused("url_refused", "the address is empty")
    if len(raw) > MAX_URL_CHARS:
        raise UrlRefused("url_too_long", f"an address is at most {MAX_URL_CHARS} characters")
    if any(ord(char) <= 32 or ord(char) == 127 or char == "\\" for char in raw):
        raise UrlRefused("url_refused", "an address holds no spaces, control characters or backslashes")
    if raw[:8].lower() != "https://":
        raise UrlRefused("url_scheme", "only https addresses are read")
    rest = raw[8:].split("#", 1)[0]
    cuts = [i for i in (rest.find("/"), rest.find("?")) if i >= 0]
    cut = min(cuts) if cuts else len(rest)
    authority, tail = rest[:cut], rest[cut:]
    if not authority:
        raise UrlRefused("url_host", "the address names no host")
    if "@" in authority:
        raise UrlRefused("url_userinfo", "an address carries no user name or password")
    if authority.startswith("["):
        raise UrlRefused("url_ip_literal", "an address names a host, not an IP address")
    host_part, separator, port = authority.partition(":")
    if separator and port != "443":
        raise UrlRefused("url_port", "only port 443 is read")
    host = canonical_host(host_part, allow_unicode=True)
    if host is None:
        raise UrlRefused("url_host", "the host is not a valid public host name")
    path = tail if tail.startswith("/") else "/" + tail
    url = f"https://{host}{quote(path, safe=_PATH_SAFE)}"
    if len(url) > MAX_URL_CHARS:
        raise UrlRefused("url_too_long", f"an address is at most {MAX_URL_CHARS} characters")
    return url, host


def link_reference_step(value: Any) -> str | None:
    match = _LINK_REFERENCE.match(value) if isinstance(value, str) else None
    return match.group(1) if match else None


def is_permanent(code: str) -> bool:
    if code.startswith("http_"):
        status = int(code[5:] or 0)
        return 300 <= status < 500 and status not in TRANSIENT_STATUSES
    return code in PERMANENT_CODES


class _NoCookies(http.cookiejar.CookiePolicy):
    netscape = True
    rfc2965 = False
    hide_cookie2 = True

    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False

    def domain_return_ok(self, domain, request):
        return False

    def path_return_ok(self, path, request):
        return False


class _Gate:
    def __init__(self, deadline_at: float) -> None:
        self.deadline_at = deadline_at
        self.cancel = threading.Event()

    def remaining(self, error: type[Exception]) -> float:
        left = self.deadline_at - time.monotonic()
        if self.cancel.is_set() or left <= 0:
            raise error("the deadline of this page passed")
        return left


def _clamp(left: float, timeout: float | None) -> float:
    return left if timeout is None else min(left, timeout)


class _DeadlineStream(httpcore.NetworkStream):
    def __init__(self, inner: httpcore.NetworkStream, gate: _Gate) -> None:
        self._inner = inner
        self._gate = gate

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        left = self._gate.remaining(httpcore.ReadTimeout)
        return self._inner.read(max_bytes, timeout=_clamp(left, timeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        left = self._gate.remaining(httpcore.WriteTimeout)
        self._inner.write(buffer, timeout=_clamp(left, timeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(
        self, ssl_context: ssl.SSLContext, server_hostname: str | None = None, timeout: float | None = None
    ) -> httpcore.NetworkStream:
        left = self._gate.remaining(httpcore.ConnectTimeout)
        secured = self._inner.start_tls(ssl_context, server_hostname=server_hostname, timeout=_clamp(left, timeout))
        try:
            self._gate.remaining(httpcore.ConnectTimeout)
        except httpcore.ConnectTimeout:
            secured.close()
            raise
        return _DeadlineStream(secured, self._gate)

    def get_extra_info(self, info: str) -> Any:
        return self._inner.get_extra_info(info)


class _DeadlineBackend(httpcore.NetworkBackend):
    def __init__(self, inner: httpcore.NetworkBackend, gate: _Gate) -> None:
        self._inner = inner
        self._gate = gate

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        left = self._gate.remaining(httpcore.ConnectTimeout)
        stream = self._inner.connect_tcp(
            host, port, timeout=_clamp(left, timeout), local_address=local_address, socket_options=socket_options
        )
        try:
            self._gate.remaining(httpcore.ConnectTimeout)
        except httpcore.ConnectTimeout:
            stream.close()
            raise
        return _DeadlineStream(stream, self._gate)

    def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options: Any = None):
        raise httpcore.ConnectError("unix sockets are not used for web reads")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


class _WebTransport(guard.SSRFGuardTransport):
    def __init__(self, deadline_at: float) -> None:
        super().__init__(https_only=True, private_networks="refuse", require_global=True)
        self._deadline_at = deadline_at
        self.gate = _Gate(deadline_at)
        self._pool._network_backend = _DeadlineBackend(self._pool._network_backend, self.gate)

    def _resolve(self, url: str) -> tuple[bool, str, str]:
        box: dict[str, Any] = {}

        def lookup() -> None:
            try:
                box["answer"] = guard.resolve_safe(url, https_only=True, private_networks="refuse", require_global=True)
            except (OSError, ValueError) as exc:
                box["error"] = exc

        worker = threading.Thread(target=lookup, daemon=True)
        worker.start()
        worker.join(max(self._deadline_at - time.monotonic(), 0.01))
        if worker.is_alive():
            return False, "dns_timeout", ""
        if "answer" not in box:
            return False, "dns_failure: the lookup failed", ""
        return box["answer"]


def make_transport(deadline_at: float) -> httpx.BaseTransport:
    return _WebTransport(deadline_at)


def _client(transport: httpx.BaseTransport) -> httpx.Client:
    client = httpx.Client(
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,text/plain;q=0.9,application/json;q=0.8",
            "Accept-Encoding": "identity",
        },
    )
    client.cookies.jar.set_policy(_NoCookies())
    return client


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self.size = 0
        self.overflow = False
        self.title_parts: list[str] = []
        self.in_title = False
        self.skipped = 0
        self.anchors: list[tuple[str, str]] = []
        self.anchor_href: str | None = None
        self.anchor_parts: list[str] = []

    def _close_anchor(self) -> None:
        if self.anchor_href is not None and len(self.anchors) < MAX_ANCHORS_SEEN:
            self.anchors.append((self.anchor_href, _squash("".join(self.anchor_parts))))
        self.anchor_href = None
        self.anchor_parts = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_CONTENT:
            self.skipped += 1
            return
        if self.skipped:
            return
        if tag == "title":
            self.in_title = True
        if tag in _BLOCKS:
            self._add("\n")
        if tag == "a":
            self._close_anchor()
            href = dict(attrs).get("href")
            if href:
                self.anchor_href = href

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_CONTENT or self.skipped:
            return
        if tag in _BLOCKS:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_CONTENT:
            self.skipped = max(self.skipped - 1, 0)
            return
        if self.skipped:
            return
        if tag == "title":
            self.in_title = False
        if tag == "a":
            self._close_anchor()
        if tag in _BLOCKS:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self.skipped:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.anchor_href is not None and len(self.anchor_parts) < 200:
            self.anchor_parts.append(data)
        self._add(data)

    def _add(self, text: str) -> None:
        if self.size > MAX_TEXT_CHARS * 2:
            self.overflow = True
            return
        self.chunks.append(text)
        self.size += len(text)

    def finish(self) -> tuple[str, str, bool]:
        self._close_anchor()
        lines = [re.sub(r"[ \t\r\f\v\xa0]+", " ", line).strip() for line in "".join(self.chunks).split("\n")]
        kept: list[str] = []
        for line in lines:
            if line or (kept and kept[-1]):
                kept.append(line)
        text = "\n".join(kept).strip()
        return text, _squash("".join(self.title_parts))[:MAX_TITLE_CHARS], self.overflow


_CHARSETS = re.compile(r"utf-?8|us-ascii|ascii|iso-8859-(?:[1-9]|1[0-5])|windows-125[0-8]")


def _decode(body: bytes, content_type: str) -> str:
    charset = "utf-8"
    match = re.search(r"charset=([\w.\-]+)", content_type, re.IGNORECASE)
    if match and _CHARSETS.fullmatch(match.group(1).lower()):
        charset = match.group(1)
    try:
        text = body.decode(charset, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    return text.replace("\x00", "")


def _links(anchors: list[tuple[str, str]], base: str, host: str, scope: Iterable[str]) -> list[dict[str, str]]:
    scope = list(scope)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, label in anchors:
        target = href.strip()
        if not target or target.startswith("#"):
            continue
        try:
            url, link_host = check_url(urljoin(base, target))
        except (UrlRefused, ValueError):
            continue
        if link_host != host or not host_in_scope(link_host, scope) or url in seen:
            continue
        seen.add(url)
        out.append({"text": label[:MAX_LINK_TEXT_CHARS], "url": url})
        if len(out) >= MAX_LINKS:
            break
    return out


def failure(url: str, final_url: str, code: str) -> dict[str, Any]:
    return {
        "url": url,
        "final_url": final_url,
        "status": "error",
        "error_code": code,
        "title": "",
        "text": "",
        "links": [],
        "truncated": False,
        "fetched_at": datetime.now(UTC).isoformat(),
        "content_digest": "",
    }


def _read(response: httpx.Response, deadline_at: float) -> bytes:
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("", "identity"):
        raise _Failed("compressed_body")
    media = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if media not in ALLOWED_CONTENT_TYPES:
        raise _Failed("unsupported_content_type")
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _Failed("too_large")
    if response.is_stream_consumed:
        if len(response.content) > MAX_BODY_BYTES:
            raise _Failed("too_large")
        return response.content
    body = bytearray()
    for chunk in response.iter_raw():
        if time.monotonic() >= deadline_at:
            raise _Failed("timeout")
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise _Failed("too_large")
    return bytes(body)


def _sanitize_html(text: str) -> tuple[str, bool]:
    pieces: list[str] = []
    position = 0
    cut = False
    marker = re.compile(r"<!--|<[!?]")
    while True:
        found = marker.search(text, position)
        if found is None:
            pieces.append(text[position:])
            break
        pieces.append(text[position : found.start()])
        closer = "-->" if found.group() == "<!--" else ">"
        end = text.find(closer, found.end())
        if end == -1:
            cut = True
            break
        position = end + len(closer)
        pieces.append(" ")
    clean = "".join(pieces)
    tail = clean.find("<", clean.rfind(">") + 1)
    if tail != -1:
        clean = clean[:tail]
        cut = True
    return clean, cut


def _extract_html(decoded: str, deadline_at: float) -> tuple[_Extractor, bool]:
    cut = len(decoded) > MAX_HTML_CHARS
    clean, unterminated = _sanitize_html(decoded[:MAX_HTML_CHARS])
    extractor = _Extractor()
    try:
        for start in range(0, len(clean), PARSE_CHUNK_CHARS):
            if time.monotonic() >= deadline_at:
                raise _Failed("timeout")
            extractor.feed(clean[start : start + PARSE_CHUNK_CHARS])
        extractor.close()
    except _Failed:
        raise
    except Exception as exc:
        raise _Failed("parse_error") from exc
    return extractor, cut or unterminated


def _page(
    requested: str,
    logical: str,
    host: str,
    response: httpx.Response,
    body: bytes,
    scope: list[str],
    deadline_at: float,
) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    media = content_type.split(";")[0].strip().lower()
    decoded = _decode(body, content_type)
    title = ""
    anchors: list[tuple[str, str]] = []
    overflow = False
    if media == "text/html":
        extractor, cut = _extract_html(decoded, deadline_at)
        text, title, overflow = extractor.finish()
        overflow = overflow or cut
        anchors = extractor.anchors
    else:
        text = decoded.strip()
    truncated = overflow or len(text) > MAX_TEXT_CHARS
    return {
        "url": requested,
        "final_url": logical,
        "status": "ok",
        "title": title,
        "text": text[:MAX_TEXT_CHARS],
        "links": _links(anchors, logical, host, scope),
        "truncated": truncated,
        "fetched_at": datetime.now(UTC).isoformat(),
        "content_digest": "sha256:" + hashlib.sha256(body).hexdigest(),
    }


def _refusal_code(reason: str) -> str:
    if reason.startswith("dns_timeout"):
        return "timeout"
    if reason.startswith("dns_failure"):
        return "dns_failure"
    return "address_refused"


def fetch_one(requested: str, scope: Iterable[str], deadline_at: float) -> dict[str, Any]:
    scope = list(scope)
    try:
        logical, host = check_url(requested)
    except UrlRefused as exc:
        return failure(requested, requested, exc.code)
    if not host_in_scope(host, scope):
        return failure(requested, logical, "domain_not_allowed")
    transport = make_transport(deadline_at)
    client = _client(transport)
    progress: dict[str, Any] = {"logical": logical}

    def work() -> None:
        progress["result"] = _exchange(requested, scope, deadline_at, client, progress, host)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(max(deadline_at - time.monotonic(), 0))
    if worker.is_alive():
        gate = getattr(transport, "gate", None)
        if gate is not None:
            gate.cancel.set()
        try:
            client.close()
        except (httpx.HTTPError, OSError, RuntimeError):
            pass
        return failure(requested, progress["logical"], "timeout")
    return progress.get("result") or failure(requested, progress["logical"], "network_error")


def _exchange(
    requested: str,
    scope: list[str],
    deadline_at: float,
    client: httpx.Client,
    progress: dict[str, Any],
    host: str,
) -> dict[str, Any]:
    logical = progress["logical"]
    try:
        for hop in range(MAX_REDIRECTS + 1):
            remaining = deadline_at - time.monotonic()
            if remaining <= 0:
                return failure(requested, logical, "timeout")
            request = client.build_request(
                "GET",
                logical,
                timeout=httpx.Timeout(
                    connect=remaining,
                    read=min(remaining, CHUNK_TIMEOUT_SECONDS),
                    write=min(remaining, CHUNK_TIMEOUT_SECONDS),
                    pool=remaining,
                ),
            )
            response = client.send(request, stream=True)
            try:
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location", "").strip()
                    if not location:
                        return failure(requested, logical, "redirect_invalid")
                    if hop == MAX_REDIRECTS:
                        return failure(requested, logical, "too_many_redirects")
                    try:
                        target, target_host = check_url(urljoin(logical, location))
                    except (UrlRefused, ValueError):
                        return failure(requested, logical, "redirect_refused")
                    if not host_in_scope(target_host, scope):
                        return failure(requested, logical, "redirect_refused")
                    logical, host = target, target_host
                    progress["logical"] = logical
                    continue
                if not 200 <= response.status_code < 300:
                    return failure(requested, logical, f"http_{response.status_code}")
                body = _read(response, deadline_at)
                return _page(requested, logical, host, response, body, scope, deadline_at)
            finally:
                response.close()
        return failure(requested, logical, "too_many_redirects")
    except _Failed as exc:
        return failure(requested, logical, exc.code)
    except guard.SSRFRejected as exc:
        return failure(requested, logical, _refusal_code(exc.reason))
    except httpx.TimeoutException:
        return failure(requested, logical, "timeout")
    except httpx.HTTPError:
        return failure(requested, logical, "network_error")
    finally:
        client.close()


def fetch_all(
    urls: Iterable[str], scope: Iterable[str], clock: Callable[[], float] = time.monotonic
) -> list[dict[str, Any]]:
    scope = list(scope)
    started = clock()
    results: list[dict[str, Any]] = []
    for url in urls:
        left = CALL_SECONDS - (clock() - started)
        if left <= 0:
            results.append(failure(url, url, "call_deadline"))
            continue
        results.append(fetch_one(url, scope, time.monotonic() + min(PER_URL_SECONDS, left)))
    return results


def _size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _fit(result: dict[str, Any], allowance: int) -> dict[str, Any]:
    fitted = dict(result)
    links = list(fitted["links"])
    while links and _size(fitted) > allowance:
        links = links[: len(links) // 2]
        fitted["links"] = links
        fitted["truncated"] = True
    while fitted["text"] and _size(fitted) > allowance:
        excess = _size(fitted) - allowance
        fitted["text"] = fitted["text"][: max(len(fitted["text"]) - max(excess, 1), 0)]
        fitted["truncated"] = True
    return fitted


def shape_output(results: list[dict[str, Any]], domains: Iterable[str]) -> dict[str, Any]:
    sources = [f"{SOURCE_KIND}:{domain}" for domain in sorted(set(domains))]
    allowance = (MAX_OUTPUT_BYTES - _size(sources) - 256) // max(len(results), 1)
    return {"results": [_fit(result, allowance) for result in results], "sources": sources}


def all_failed(results: list[dict[str, Any]]) -> tuple[bool, bool]:
    errors = [r for r in results if r["status"] == "error"]
    if not results or len(errors) != len(results):
        return False, False
    return True, all(is_permanent(str(r["error_code"])) for r in errors)


def failure_summary(results: Mapping[str, Any] | list[dict[str, Any]]) -> str:
    codes = sorted({str(r["error_code"]) for r in results if isinstance(r, Mapping) and r.get("status") == "error"})
    return "no page could be read: " + ", ".join(codes)
