from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from src.knowledge_import import confluence_client
from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError
from src.net.ssrf_safe_client import SSRFRejected

BASE = "https://api.atlassian.com/ex/confluence/cloud-1/wiki"
TOKEN = "AT-secret-token"


class Wire:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.sent: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url, headers, client=None):
        self.sent.append((url, dict(headers)))
        status, headers_out, body = self.responses.pop(0)
        return status, {k.lower(): v for k, v in headers_out.items()}, json.dumps(body).encode()


def ok(body, **headers):
    return 200, headers, body


@pytest.fixture
def sleeps():
    return []


def client(sleeps, **kwargs):
    return ConfluenceClient(base=BASE, authorization=lambda: f"Bearer {TOKEN}", sleep=sleeps.append, **kwargs)


def test_pagination_follows_next_links_with_and_without_the_wiki_prefix(monkeypatch, sleeps):
    wire = Wire(
        ok({"results": [{"id": "1"}], "_links": {"next": "/wiki/api/v2/pages?cursor=a&limit=2"}}),
        ok({"results": [{"id": "2"}], "_links": {"next": "/api/v2/pages?cursor=b&limit=2"}}),
        ok({"results": [{"id": "3"}], "_links": {}}),
    )
    monkeypatch.setattr(confluence_client, "_send", wire)
    c = client(sleeps)
    seen, target = [], c.target("/api/v2/pages", {"limit": 2})
    while target:
        page = c.get(target)
        seen += [r["id"] for r in page.data["results"]]
        target = page.next
    assert seen == ["1", "2", "3"]
    assert [u for u, _ in wire.sent] == [
        f"{BASE}/api/v2/pages?limit=2",
        f"{BASE}/api/v2/pages?cursor=a&limit=2",
        f"{BASE}/api/v2/pages?cursor=b&limit=2",
    ]
    assert c.requests == 3


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/wiki/api/v2/pages?cursor=x",
        "https://api.atlassian.com/ex/confluence/cloud-2/wiki/api/v2/pages?cursor=x",
        "http://api.atlassian.com/ex/confluence/cloud-1/wiki/api/v2/pages?cursor=x",
        "https://user:pw@api.atlassian.com/ex/confluence/cloud-1/wiki/api/v2/pages",
        "https://api.atlassian.com:8443/ex/confluence/cloud-1/wiki/api/v2/pages",
        "//evil.example/api/v2/pages",
        "/api/v2/../../admin",
        "/api/v2/%2e%2e/x",
        "/other/path",
    ],
)
def test_a_next_link_outside_the_tenant_is_refused_before_any_request_is_sent(monkeypatch, sleeps, link):
    wire = Wire(ok({"results": [], "_links": {"next": link}}))
    monkeypatch.setattr(confluence_client, "_send", wire)
    c = client(sleeps)
    page = c.get(c.target("/api/v2/pages"))
    assert page.next is None and page.next_rejected is True
    assert len(wire.sent) == 1
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(link)
    assert excinfo.value.code == "bad_link"
    assert len(wire.sent) == 1


def test_a_redirect_is_not_followed_and_never_carries_the_credential(monkeypatch, sleeps):
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append((str(request.url), request.headers.get("authorization")))
        if request.url.host == "api.atlassian.com":
            return httpx.Response(302, headers={"location": "https://evil.example/steal"})
        return httpx.Response(200, json={})

    def fake_build_client(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["https_only"] is True
        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)

    monkeypatch.setattr(confluence_client, "build_client", fake_build_client)
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "redirect_refused"
    assert [host for host, _ in hits] == [f"{BASE}/api/v2/spaces"]


def test_a_429_sleeps_a_short_retry_after_and_defers_a_long_one(monkeypatch, sleeps):
    wire = Wire((429, {"Retry-After": "7"}, {}), ok({"results": []}), (429, {"Retry-After": "3600"}, {}))
    monkeypatch.setattr(confluence_client, "_send", wire)
    c = client(sleeps)
    assert c.get(c.target("/api/v2/spaces")).data == {"results": []}
    assert sleeps == [7.0]
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "rate_limited" and excinfo.value.retry_after == 3600.0
    assert sleeps == [7.0]


def test_a_429_seen_by_one_thread_pauses_the_next_request_of_another(monkeypatch):
    import threading

    events: list[tuple] = []
    wire = Wire((429, {"Retry-After": "5"}, {}), ok({"results": []}), ok({"results": []}))

    def send(url, headers, client=None):
        events.append(("send", threading.current_thread().name))
        return wire(url, headers)

    monkeypatch.setattr(confluence_client, "_send", send)
    c = ConfluenceClient(
        base=BASE,
        authorization=lambda: f"Bearer {TOKEN}",
        sleep=lambda seconds: events.append(("sleep", threading.current_thread().name, seconds)),
        clock=lambda: 100.0,
    )
    for name in ("first", "second"):
        worker = threading.Thread(target=lambda: c.get(c.target("/api/v2/spaces")), name=name)
        worker.start()
        worker.join()
    assert events == [
        ("send", "first"),
        ("sleep", "first", 5.0),
        ("send", "first"),
        ("sleep", "second", 5.0),
        ("send", "second"),
    ]
    assert c.throttled == 1


def test_a_pause_extended_while_a_thread_sleeps_is_waited_out_in_full(monkeypatch):
    import threading

    events: list[tuple] = []
    now = {"t": 100.0}
    wire = Wire(
        (429, {"Retry-After": "5"}, {}),
        ok({"results": []}),
        (429, {"Retry-After": "20"}, {}),
        ok({"results": []}),
        ok({"results": []}),
    )

    def send(url, headers, client=None):
        events.append(("send", threading.current_thread().name))
        return wire(url, headers)

    def fetch(name):
        worker = threading.Thread(target=lambda: c.get(c.target("/api/v2/spaces")), name=name)
        worker.start()
        worker.join()

    def sleep(seconds):
        name = threading.current_thread().name
        events.append(("sleep", name, seconds))
        if name == "second":
            if len([e for e in events if e[:2] == ("sleep", "second")]) == 1:
                fetch("third")
            now["t"] += seconds

    monkeypatch.setattr(confluence_client, "_send", send)
    c = ConfluenceClient(base=BASE, authorization=lambda: f"Bearer {TOKEN}", sleep=sleep, clock=lambda: now["t"])
    fetch("first")
    fetch("second")
    assert events == [
        ("send", "first"),
        ("sleep", "first", 5.0),
        ("send", "first"),
        ("sleep", "second", 5.0),
        ("sleep", "third", 5.0),
        ("send", "third"),
        ("sleep", "third", 20.0),
        ("send", "third"),
        ("sleep", "second", 15.0),
        ("send", "second"),
    ]


def test_a_retry_after_http_date_is_honoured_in_full(monkeypatch, sleeps):
    later = format_datetime(datetime.now(UTC) + timedelta(hours=2), usegmt=True)
    monkeypatch.setattr(confluence_client, "_send", Wire((429, {"Retry-After": later}, {})))
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert 7000 < excinfo.value.retry_after <= 7200


def test_server_errors_are_retried_a_bounded_number_of_times_with_backoff(monkeypatch, sleeps):
    wire = Wire(*[(503, {}, {})] * confluence_client.MAX_ATTEMPTS)
    monkeypatch.setattr(confluence_client, "_send", wire)
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "upstream_error"
    assert len(wire.sent) == confluence_client.MAX_ATTEMPTS
    assert sleeps == [1.0, 2.0, 4.0, 8.0]


def test_a_401_refreshes_once_then_is_unauthorized_and_headers_are_recorded(monkeypatch, sleeps):
    wire = Wire(
        (401, {"X-RateLimit-Remaining": "12", "Bad": "x"}, {}),
        ok({"results": []}, **{"X-RateLimit-Limit": "100", "RateLimit-Reason": "bad value ; drop"}),
        (401, {}, {}),
        (401, {}, {}),
    )
    monkeypatch.setattr(confluence_client, "_send", wire)
    refreshed = []
    c = client(sleeps, refresh=lambda: refreshed.append(1) or "Bearer NEW")
    c.get(c.target("/api/v2/spaces"))
    assert wire.sent[1][1]["Authorization"] == "Bearer NEW" and refreshed == [1]
    assert c.rate_limit == {"x-ratelimit-remaining": "12", "x-ratelimit-limit": "100"}
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "unauthorized"


def test_an_oversized_response_is_refused(monkeypatch, sleeps):
    def handler(request):
        return httpx.Response(200, content=b"x" * (confluence_client.MAX_RESPONSE_BYTES + 1))

    monkeypatch.setattr(
        confluence_client,
        "build_client",
        lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False),
    )
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "response_too_large"


def test_errors_carry_no_token_url_or_query(monkeypatch, sleeps):
    def boom(request):
        raise httpx.ConnectError(f"cannot reach {request.url} with {TOKEN}")

    monkeypatch.setattr(
        confluence_client,
        "build_client",
        lambda **kw: httpx.Client(transport=httpx.MockTransport(boom), follow_redirects=False),
    )
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/pages", {"cursor": "secret-cursor"}))
    error = excinfo.value
    assert error.code == "unreachable"
    assert error.__cause__ is None and error.__suppress_context__ is True
    assert TOKEN not in str(error) and "secret-cursor" not in repr(error) and "api.atlassian.com" not in str(error)


DOWNLOAD = "/rest/api/content/20/child/attachment/1/download"


def _built_clients(monkeypatch, handler):
    built: list[httpx.Client] = []

    def build(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["https_only"] is True
        tag = len(built)
        made = httpx.Client(
            transport=httpx.MockTransport(lambda request: handler(tag, request)), follow_redirects=False
        )
        built.append(made)
        return made

    monkeypatch.setattr(confluence_client, "build_client", build)
    return built


def test_requests_to_the_site_share_one_connection_even_after_an_oversized_answer(monkeypatch, sleeps):
    answers = iter([b"x" * (confluence_client.MAX_RESPONSE_BYTES + 1)] + [json.dumps({"results": []}).encode()] * 4)
    served: list[int] = []

    def handler(tag, request):
        served.append(tag)
        if request.url.path.endswith("/download"):
            return httpx.Response(200, content=b"file")
        return httpx.Response(200, content=next(answers))

    built = _built_clients(monkeypatch, handler)
    c = client(sleeps)
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "response_too_large"
    for _ in range(3):
        assert c.get(c.target("/api/v2/spaces")).data == {"results": []}
    written: list[bytes] = []
    assert c.download(DOWNLOAD, {"version": 1}, written.append, max_bytes=100) == 4
    assert written == [b"file"] and served == [0] * 5 and len(built) == 1
    assert "authorization" not in built[0].headers
    c.close()
    c.close()
    assert built[0].is_closed
    assert c.get(c.target("/api/v2/spaces")).data == {"results": []}
    assert len(built) == 2 and built[1].is_closed


def test_a_download_redirected_to_another_host_never_rides_the_site_connection(monkeypatch, sleeps):
    seen: list[tuple[int, str, str | None]] = []

    def handler(tag, request):
        seen.append((tag, request.url.host, request.headers.get("authorization")))
        if request.url.host == "api.atlassian.com":
            if request.url.path.endswith("/download"):
                return httpx.Response(302, headers={"location": "https://media.atlassian.com/file/1/binary"})
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, content=b"file")

    built = _built_clients(monkeypatch, handler)
    c = client(sleeps)
    c.get(c.target("/api/v2/spaces"))
    c.download(DOWNLOAD, {"version": 1}, lambda chunk: None, max_bytes=100)
    c.get(c.target("/api/v2/spaces"))
    site = {tag for tag, host, _ in seen if host == "api.atlassian.com"}
    media = {tag for tag, host, _ in seen if host == "media.atlassian.com"}
    assert site == {0} and media and not media & site
    assert [auth for _, host, auth in seen if host == "media.atlassian.com"] == [None]
    c.close()
    assert built[0].is_closed


def test_a_timed_out_request_is_retried_and_a_lasting_outage_still_ends_unreachable(monkeypatch, sleeps):
    timeouts = {"left": 1}
    served: list[str] = []

    def handler(tag, request):
        served.append(request.url.path)
        if request.url.path.endswith("/blocked"):
            raise SSRFRejected("private address")
        if timeouts["left"]:
            timeouts["left"] -= 1
            raise httpx.ReadTimeout("slow export view", request=request)
        if request.url.path.endswith("/download"):
            if "partial" in request.url.query.decode():

                def cut():
                    yield b"x" * confluence_client.DOWNLOAD_CHUNK_BYTES
                    raise httpx.ReadError("connection reset", request=request)

                return httpx.Response(200, content=cut())
            return httpx.Response(200, content=b"file")
        return httpx.Response(200, json={"results": []})

    _built_clients(monkeypatch, handler)
    c = client(sleeps)
    assert c.get(c.target("/api/v2/spaces")).data == {"results": []}
    assert sleeps == [1.0] and len(served) == 2

    timeouts["left"] = 1
    written: list[bytes] = []
    assert c.download(DOWNLOAD, {"version": 1}, written.append, max_bytes=100) == 4
    assert written == [b"file"] and sleeps == [1.0, 1.0] and len(served) == 4

    with pytest.raises(ConfluenceError) as cut_off:
        c.download(DOWNLOAD, {"version": 1, "partial": 1}, written.append, max_bytes=1 << 20)
    assert cut_off.value.code == "unreachable" and len(served) == 5 and sleeps == [1.0, 1.0]

    timeouts["left"] = confluence_client.MAX_ATTEMPTS
    with pytest.raises(ConfluenceError) as excinfo:
        c.get(c.target("/api/v2/spaces"))
    assert excinfo.value.code == "unreachable"
    assert len(served) == 5 + confluence_client.MAX_ATTEMPTS
    assert sleeps[2:] == [1.0, 2.0, 4.0, 8.0]

    with pytest.raises(ConfluenceError) as refused:
        c.get(c.target("/api/v2/blocked"))
    assert refused.value.code == "unreachable" and len(sleeps) == 6
    assert len(served) == 6 + confluence_client.MAX_ATTEMPTS


def test_a_cookie_set_by_the_site_is_never_sent_back(monkeypatch, sleeps):
    sent: list[str | None] = []

    def handler(tag, request):
        sent.append(request.headers.get("cookie"))
        if request.url.path.endswith("/download"):
            return httpx.Response(200, headers={"set-cookie": "file=1; Path=/; Secure"}, content=b"file")
        return httpx.Response(200, headers={"set-cookie": "session=abc; Path=/; Secure"}, json={"results": []})

    _built_clients(monkeypatch, handler)
    c = client(sleeps)
    c.get(c.target("/api/v2/spaces"))
    c.download(DOWNLOAD, {"version": 1}, lambda chunk: None, max_bytes=100)
    c.get(c.target("/api/v2/spaces"))
    assert sent == [None, None, None]
    c.close()


def test_parallel_rate_limits_keep_the_longest_wait(monkeypatch):
    import threading

    together = threading.Barrier(2)

    def send(url, headers, *, client=None):
        together.wait(timeout=10)
        return 429, {"retry-after": "120" if "long" in url else "40"}, b"{}"

    monkeypatch.setattr(confluence_client, "_send", send)
    c = ConfluenceClient(base=BASE, authorization=lambda: f"Bearer {TOKEN}", clock=lambda: 100.0)
    raised: list[float] = []

    def fetch(path):
        try:
            c.get(c.target(path, {}))
        except ConfluenceError as exc:
            raised.append(exc.retry_after)

    threads = [threading.Thread(target=fetch, args=(p,)) for p in ("/api/v2/long", "/api/v2/short")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert len(raised) == 2
    assert c.pause_remaining() == 120.0
