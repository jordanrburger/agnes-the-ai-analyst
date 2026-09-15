"""Browser + API E2E harness for Publications (spec §20/§21, plan Task 12).

Runs against the self-contained stack in ``docker-compose.yml`` (Postgres +
SeaweedFS + the Agnes app, `publications.host=hub.localhost`) — see
``README.md`` for how to bring it up manually. Gated behind two opt-ins,
mirroring the shape of the cloud-chat suite in ``tests/e2e/``:

  * ``AGNES_E2E_PUBLICATIONS=1`` — required to build/boot the docker-compose
    stack. Without it every test here skips.
  * Playwright + a Chromium binary must be installed::

        pip install -e ".[dev]"
        playwright install chromium --with-deps

    Missing either skips the browser-driven tests (not the pure-API ones,
    which only need ``httpx``).

The stack runs with ``LOCAL_DEV_MODE=1`` — every request to the MAIN origin
authenticates as the seeded admin (``dev@localhost``) with no cookie or
token needed, so the "publish via the API" steps are a plain
``httpx.Client`` against ``http://localhost:<port>``. The READER host
(``http://hub.localhost:<port>``) is unaffected by that flag — its own
resolver (``app/publications/reader_auth.py``) never consults
``LOCAL_DEV_MODE`` — so the handoff, unlock and guest tests below exercise
the real cookie/redirect machinery, not a bypass.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:  # pragma: no cover — covered by skip below
    httpx = None  # type: ignore[assignment]
    _HTTPX_AVAILABLE = False

try:
    from playwright.sync_api import Error as _PlaywrightError
    from playwright.sync_api import sync_playwright as _sync_playwright

    _PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover — covered by skip below
    _sync_playwright = None  # type: ignore[assignment]
    _PlaywrightError = Exception  # type: ignore[assignment,misc]
    _PLAYWRIGHT_AVAILABLE = False


_COMPOSE_FILE = Path(__file__).parent / "docker-compose.yml"
_PORT = os.environ.get("AGNES_E2E_PUBLICATIONS_PORT", "8010")
_MAIN_BASE = f"http://localhost:{_PORT}"
_READER_BASE = f"http://hub.localhost:{_PORT}"
_HEALTH_TIMEOUT_SECONDS = 180


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(["docker", "compose", "version"], check=False, capture_output=True, timeout=5)
    except (subprocess.SubprocessError, OSError):
        return False
    return result.returncode == 0


def _hub_localhost_resolves() -> bool:
    """``*.localhost`` resolves to loopback by OS/browser convention (RFC
    6761 §6.3) on a modern macOS/Linux setup — but not universally, so this
    is checked rather than assumed. See README.md's fallback."""
    try:
        socket.gethostbyname("hub.localhost")
        return True
    except OSError:
        return False


def _wait_for_health(base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/api/health", timeout=2) as resp:
                if 200 <= resp.status < 300:
                    return
        except (urllib.error.URLError, OSError) as exc:
            last_err = exc
        time.sleep(1.5)
    raise RuntimeError(f"agnes container did not become healthy within {timeout}s: {last_err!r}")


@pytest.fixture(scope="session")
def publications_e2e() -> Iterator[tuple[str, str]]:
    """Bring up docker-compose.yml, yield (main_base, reader_base), tear down."""
    if not os.environ.get("AGNES_E2E_PUBLICATIONS"):
        pytest.skip("Publications E2E disabled — set AGNES_E2E_PUBLICATIONS=1")
    if not _docker_available():
        pytest.skip("docker compose (v2) not available on PATH")
    if not _hub_localhost_resolves():
        pytest.skip(
            "hub.localhost does not resolve on this host — add '127.0.0.1 hub.localhost' to /etc/hosts (see README.md)"
        )

    compose_args = ["docker", "compose", "-f", str(_COMPOSE_FILE)]
    subprocess.run([*compose_args, "up", "-d", "--build"], check=True)
    try:
        _wait_for_health(_MAIN_BASE, _HEALTH_TIMEOUT_SECONDS)
        yield _MAIN_BASE, _READER_BASE
    finally:
        subprocess.run([*compose_args, "down", "-v"], check=False)


@pytest.fixture(scope="session")
def api(publications_e2e: tuple[str, str]) -> Iterator[httpx.Client]:
    if not _HTTPX_AVAILABLE:
        pytest.skip("httpx not installed")
    main_base, _ = publications_e2e
    with httpx.Client(base_url=main_base, timeout=30) as client:
        yield client


@pytest.fixture(scope="session")
def chrome(publications_e2e: tuple[str, str]):
    if not _PLAYWRIGHT_AVAILABLE:
        pytest.skip("playwright not installed — pip install -e '.[dev]'")
    try:
        pw = _sync_playwright().start()
        try:
            browser = pw.chromium.launch()
        except _PlaywrightError as exc:
            pw.stop()
            pytest.skip(f"chromium not installed — run `playwright install chromium --with-deps` ({exc})")
        yield browser
        browser.close()
        pw.stop()
    except _PlaywrightError as exc:  # pragma: no cover
        pytest.skip(f"playwright start failed: {exc}")


@pytest.fixture
def page(chrome):
    # ignore_https_errors: the `caddy` service in docker-compose.yml
    # terminates TLS for the reader host with a Caddy-managed self-signed
    # cert (`tls internal`) — the instance handoff's hardcoded
    # `https://<host>/_handoff` redirect target needs a real TLS listener,
    # and a lab/dev self-signed cert is what that gets. See Caddyfile.
    ctx = chrome.new_context(ignore_https_errors=True)
    p = ctx.new_page()
    yield p
    ctx.close()


def _create_publication(api_client: httpx.Client, **kwargs) -> dict:
    resp = api_client.post("/api/publications", json=kwargs)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _reader_url(reader_base: str, share_id: str, suffix: str = "") -> str:
    return f"{reader_base}/p/{share_id}{suffix}"


# ---------------------------------------------------------------------------
# 1. Publish Markdown via the API; open on the host
# ---------------------------------------------------------------------------


def test_publish_markdown_and_open_on_host(publications_e2e, api, page):
    _, reader_base = publications_e2e
    pub = _create_publication(
        api,
        title="E2E Markdown",
        markdown="# Hello\n\nThis publication proves the reader host renders Markdown.",
        visibility="public",
    )
    url = _reader_url(reader_base, pub["share_id"])

    responses = []
    page.on("response", lambda r: responses.append(r))
    page.goto(url, wait_until="domcontentloaded")

    assert "Hello" in page.content()
    doc_response = next(r for r in responses if r.url == url)
    csp = doc_response.headers.get("content-security-policy", "")
    assert "sandbox allow-scripts allow-popups allow-downloads" in csp
    assert "frame-ancestors 'none'" in csp
    assert doc_response.headers.get("x-robots-tag") == "noindex, nofollow"
    assert doc_response.headers.get("cache-control") == "private, no-store"


# ---------------------------------------------------------------------------
# 2. Cross-publication isolation: A's script cannot read B's DOM/localStorage
# ---------------------------------------------------------------------------


def test_cross_publication_isolation(publications_e2e, api, page):
    _, reader_base = publications_e2e
    pub_a = _create_publication(
        api, title="E2E Isolation A", html="<html><body>Publication A</body></html>", visibility="public"
    )
    pub_b = _create_publication(
        api, title="E2E Isolation B", html="<html><body>Publication B</body></html>", visibility="public"
    )

    storage_probe = """
        () => {
            try {
                localStorage.setItem('e2e-marker', 'A');
                return 'stored:' + localStorage.getItem('e2e-marker');
            } catch (e) {
                return 'blocked:' + e.name;
            }
        }
        """

    page.goto(_reader_url(reader_base, pub_a["share_id"]), wait_until="domcontentloaded")
    origin_a = page.evaluate("() => window.origin")
    storage_a = page.evaluate(storage_probe)

    page.goto(_reader_url(reader_base, pub_b["share_id"]), wait_until="domcontentloaded")
    origin_b = page.evaluate("() => window.origin")
    storage_b = page.evaluate(storage_probe)

    # `sandbox` without `allow-same-origin` gives every document an opaque
    # origin — reported by the browser as the literal string "null", never
    # the shared http://hub.localhost:<port> origin the two documents share
    # a Host header with — and denies `localStorage` outright (a
    # `SecurityError`) rather than merely partitioning it per origin. That is
    # a STRONGER guarantee than "B cannot read A's data": there is no shared
    # storage either publication can reach, so nothing to leak through it.
    assert origin_a == "null"
    assert origin_b == "null"
    assert storage_a.startswith("blocked:"), storage_a
    assert storage_b.startswith("blocked:"), storage_b


# ---------------------------------------------------------------------------
# 3. Service worker registration fails (worker-src 'none')
# ---------------------------------------------------------------------------


def test_service_worker_registration_fails(publications_e2e, api, page):
    _, reader_base = publications_e2e
    pub = _create_publication(
        api, title="E2E SW", html="<html><body>no workers here</body></html>", visibility="public"
    )
    page.goto(_reader_url(reader_base, pub["share_id"]), wait_until="domcontentloaded")

    result = page.evaluate(
        """
        async () => {
            try {
                await navigator.serviceWorker.register('/sw.js');
                return 'registered';
            } catch (e) {
                return 'rejected: ' + e.name;
            }
        }
        """
    )
    assert result.startswith("rejected"), result


# ---------------------------------------------------------------------------
# 4. Review select-to-comment with a guest fragment; forged selection 422
# ---------------------------------------------------------------------------


def test_guest_comment_and_forged_selection_rejected(publications_e2e, api, page):
    _, reader_base = publications_e2e
    body_text = "The getting-started guide covers installation and first sync."
    pub = _create_publication(
        api,
        title="E2E Guest Comments",
        markdown=f"# Docs\n\n{body_text}",
        visibility="public",
        comments_mode="shared",
    )
    invite_resp = api.post(f"/api/publications/{pub['id']}/invitations", json={"name": "E2E guest"})
    assert invite_resp.status_code == 201, invite_resp.text
    invitation = invite_resp.json()
    guest_header = f"{invitation['id']}.{invitation['secret']}"

    ctx_request = page.context.request

    # A real quote from the version's text — the server verifies this
    # server-side against the built document, not against whatever the
    # (author-controlled) page script claims.
    ok = ctx_request.post(
        f"{reader_base}/p/{pub['share_id']}/comments",
        headers={"X-Publication-Guest": guest_header},
        data={
            "version": pub["head_version"],
            "exact": "getting-started guide",
            "prefix": "The ",
            "suffix": " covers",
            "body": "Nice, thanks for the guide!",
        },
    )
    assert ok.status == 201, ok.text()

    # A quote that does not occur anywhere in the version — the forged
    # selection an untrustworthy author script could try to post.
    forged = ctx_request.post(
        f"{reader_base}/p/{pub['share_id']}/comments",
        headers={"X-Publication-Guest": guest_header},
        data={
            "version": pub["head_version"],
            "exact": "this exact sentence is not anywhere in the document",
            "prefix": "",
            "suffix": "",
            "body": "forged quote",
        },
    )
    assert forged.status == 422, forged.text()


# ---------------------------------------------------------------------------
# 5. Instance handoff round trip
# ---------------------------------------------------------------------------


def test_instance_handoff_round_trip(publications_e2e, api, page):
    _, reader_base = publications_e2e
    pub = _create_publication(
        api,
        title="E2E Handoff",
        markdown="# Private\n\nOnly signed-in instance members reach this page.",
        visibility="instance",
    )
    target = _reader_url(reader_base, pub["share_id"])

    # No prior visit to the main origin, no cookie set anywhere: the
    # reader host has no viewer session, so it redirects through
    # /publications/handoff on the main origin (LOCAL_DEV_MODE
    # authenticates that request from configuration, same as any other
    # main-origin call) and back to /_handoff on the reader host, which
    # mints the viewer cookie and redirects to the clean URL. The final
    # redirect uses the SAME hardcoded https://hub.localhost (no port)
    # shape `reader_urls()` builds — this hits the `caddy` TLS terminator
    # in front of the same app, not a different one, so only the path is
    # asserted, not the exact scheme/port.
    page.goto(target, wait_until="load")

    assert page.url.endswith(f"/p/{pub['share_id']}"), f"handoff did not land back on the clean URL: {page.url}"
    assert "hub.localhost" in page.url
    assert "Private" in page.content()

    cookies = {c["name"]: c for c in page.context.cookies()}
    assert "pub_session" in cookies, "handoff did not mint the viewer cookie"
    session_cookie = cookies["pub_session"]
    assert session_cookie["domain"].lstrip(".") == "hub.localhost"
    # Host-only: never the main origin's domain, and never shared with it —
    # the whole point of the handoff is that the reader host cannot see the
    # main-origin session cookie by construction.
    assert "localhost" != session_cookie["domain"]
    assert "pub_hs" not in cookies, "the one-time handoff nonce cookie should be cleared after redemption"
