"""Browser + API E2E harness for Artifacts (spec §20/§21, plan Task 12).

Runs against the self-contained stack in ``docker-compose.yml`` (Postgres +
SeaweedFS + the Agnes app, `artifacts.host=hub.localhost`) — see
``README.md`` for how to bring it up manually. Gated behind two opt-ins,
mirroring the shape of the cloud-chat suite in ``tests/e2e/``:

  * ``AGNES_E2E_ARTIFACTS=1`` — required to build/boot the docker-compose
    stack. Without it every test here skips.
  * ``AGNES_E2E_ARTIFACTS_REUSE=1`` — run against a stack that is
    already up: no rebuild before, no ``down -v`` after.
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
resolver (``app/artifacts/reader_auth.py``) never consults
``LOCAL_DEV_MODE`` — so the handoff and unlock tests below exercise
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
_PORT = os.environ.get("AGNES_E2E_ARTIFACTS_PORT", "8010")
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
def artifacts_e2e() -> Iterator[tuple[str, str]]:
    """Bring up docker-compose.yml, yield (main_base, reader_base), tear down."""
    if not os.environ.get("AGNES_E2E_ARTIFACTS"):
        pytest.skip("Artifacts E2E disabled — set AGNES_E2E_ARTIFACTS=1")
    if not _docker_available():
        pytest.skip("docker compose (v2) not available on PATH")
    if not _hub_localhost_resolves():
        pytest.skip(
            "hub.localhost does not resolve on this host — add '127.0.0.1 hub.localhost' to /etc/hosts (see README.md)"
        )

    compose_args = ["docker", "compose", "-f", str(_COMPOSE_FILE)]
    # AGNES_E2E_ARTIFACTS_REUSE=1 runs against a stack someone already
    # brought up (no rebuild, no teardown) — for a developer iterating
    # against the same stack they are testing by hand.
    reuse = bool(os.environ.get("AGNES_E2E_ARTIFACTS_REUSE"))
    if not reuse:
        subprocess.run([*compose_args, "up", "-d", "--build"], check=True)
    try:
        _wait_for_health(_MAIN_BASE, _HEALTH_TIMEOUT_SECONDS)
        yield _MAIN_BASE, _READER_BASE
    finally:
        if not reuse:
            subprocess.run([*compose_args, "down", "-v"], check=False)


@pytest.fixture(scope="session")
def api(artifacts_e2e: tuple[str, str]) -> Iterator[httpx.Client]:
    if not _HTTPX_AVAILABLE:
        pytest.skip("httpx not installed")
    main_base, _ = artifacts_e2e
    with httpx.Client(base_url=main_base, timeout=30) as client:
        yield client


@pytest.fixture(scope="session")
def chrome(artifacts_e2e: tuple[str, str]):
    if not _PLAYWRIGHT_AVAILABLE:
        pytest.skip("playwright not installed — pip install -e '.[dev]'")
    try:
        pw = _sync_playwright().start()
        try:
            browser = pw.chromium.launch(ignore_default_args=["--disable-popup-blocking"])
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


def _create_artifact(api_client: httpx.Client, **kwargs) -> dict:
    resp = api_client.post("/api/artifacts", json=kwargs)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _reader_url(reader_base: str, share_id: str, suffix: str = "") -> str:
    return f"{reader_base}/p/{share_id}{suffix}"


# ---------------------------------------------------------------------------
# 1. Publish Markdown via the API; open on the host
# ---------------------------------------------------------------------------


def test_publish_markdown_and_open_on_host(artifacts_e2e, api, page):
    _, reader_base = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Markdown",
        markdown="# Hello\n\nThis artifact proves the reader host renders Markdown.",
        visibility="public",
    )
    url = _reader_url(reader_base, pub["share_id"])

    responses = []
    page.on("response", lambda r: responses.append(r))
    page.goto(url, wait_until="domcontentloaded")

    assert "Hello" in page.content()
    doc_response = next(r for r in responses if r.url == url)
    csp = doc_response.headers.get("content-security-policy", "")
    assert "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads" in csp
    assert "frame-ancestors 'none'" in csp
    assert doc_response.headers.get("x-robots-tag") == "noindex, nofollow"
    assert doc_response.headers.get("cache-control") == "private, no-store"


# ---------------------------------------------------------------------------
# 2. Cross-artifact isolation: A's script cannot read B's DOM/localStorage
# ---------------------------------------------------------------------------


def test_cross_artifact_isolation(artifacts_e2e, api, page):
    _, reader_base = artifacts_e2e
    pub_a = _create_artifact(
        api, title="E2E Isolation A", html="<html><body>Artifact A</body></html>", visibility="public"
    )
    pub_b = _create_artifact(
        api, title="E2E Isolation B", html="<html><body>Artifact B</body></html>", visibility="public"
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
    # storage either artifact can reach, so nothing to leak through it.
    assert origin_a == "null"
    assert origin_b == "null"
    assert storage_a.startswith("blocked:"), storage_a
    assert storage_b.startswith("blocked:"), storage_b


# ---------------------------------------------------------------------------
# 3. Service worker registration fails (worker-src 'none')
# ---------------------------------------------------------------------------


def test_service_worker_registration_fails(artifacts_e2e, api, page):
    _, reader_base = artifacts_e2e
    pub = _create_artifact(api, title="E2E SW", html="<html><body>no workers here</body></html>", visibility="public")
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
# 4. Comments: a passage comment, a forged selection 422, a document comment
# ---------------------------------------------------------------------------


def test_comments_and_forged_selection_rejected(artifacts_e2e, api):
    """A passage comment is verified server-side against the built document
    (a forged quote is 422); a document comment — what an assistant sends —
    needs no anchor; an Editor marks it addressed in the next version."""
    body_text = "The getting-started guide covers installation and first sync."
    pub = _create_artifact(
        api,
        title="E2E Comments",
        markdown=f"# Docs\n\n{body_text}",
        visibility="public",
        comments_open=False,
    )
    base = f"/api/artifacts/{pub['id']}/comments"
    ok = api.post(
        base,
        json={
            "version": pub["head_version"],
            "selector": {"exact": "getting-started guide", "prefix": "The ", "suffix": " covers"},
            "body": "Nice, thanks for the guide!",
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["kind"] == "passage"

    # A quote that does not occur anywhere in the version — the forged
    # selection an untrustworthy author script could try to post.
    forged = api.post(
        base,
        json={
            "version": pub["head_version"],
            "selector": {"exact": "this exact sentence is not anywhere in the document"},
            "body": "forged quote",
        },
    )
    assert forged.status_code == 422, forged.text

    doc = api.post(base, json={"body": "## Suggested text\n\nThe guide covers setup.", "title": "Round 1"})
    assert doc.status_code == 201, doc.text
    assert doc.json()["kind"] == "document"
    v2 = api.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Docs\n\nThe guide covers setup.", "base_version": 1},
    )
    assert v2.status_code == 201, v2.text
    addressed = api.patch(
        f"{base}/{doc.json()['id']}", json={"status": "addressed", "addressed_in_version": v2.json()["number"]}
    )
    assert addressed.status_code == 200, addressed.text
    assert api.get(base, params={"status": "open"}).json()["counts"]["addressed"] == 1


# ---------------------------------------------------------------------------
# 5. Instance handoff round trip
# ---------------------------------------------------------------------------


def _goto_through_sign_in_gate(page, target: str) -> None:
    """Open an instance-only artifact the way a person does.

    The reader host answers a browser with the ``401`` sign-in gate, whose
    ``gate.js`` continues into the handoff at once. ``commit`` rather than
    ``load`` because the script navigates away while the gate is loading;
    the gate is the only page loading ``/_static/gate.js``.
    """
    page.goto(target, wait_until="commit")
    page.wait_for_function(
        "() => document.readyState === 'complete' && !document.querySelector('script[src=\"/_static/gate.js\"]')"
    )


def test_instance_handoff_round_trip(artifacts_e2e, api, page):
    _, reader_base = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Handoff",
        markdown="# Private\n\nOnly signed-in instance members reach this page.",
        visibility="instance",
    )
    target = _reader_url(reader_base, pub["share_id"])

    # No prior visit to the main origin, no cookie set anywhere: the
    # reader host has no viewer session, so it redirects through
    # /artifacts/handoff on the main origin (LOCAL_DEV_MODE
    # authenticates that request from configuration, same as any other
    # main-origin call) and back to /_handoff on the reader host, which
    # mints the viewer cookie and redirects to the clean URL. The final
    # redirect uses the SAME hardcoded https://hub.localhost (no port)
    # shape `reader_urls()` builds — this hits the `caddy` TLS terminator
    # in front of the same app, not a different one, so only the path is
    # asserted, not the exact scheme/port.
    _goto_through_sign_in_gate(page, target)

    assert page.url.endswith(f"/p/{pub['share_id']}"), f"handoff did not land back on the clean URL: {page.url}"
    assert "hub.localhost" in page.url
    assert "Private" in page.content()

    cookies = {c["name"]: c for c in page.context.cookies()}
    # Behind TLS the reader host prefixes its cookies with ``__Host-``.
    session_name = next((n for n in ("__Host-pub_session", "pub_session") if n in cookies), None)
    assert session_name, "handoff did not mint the viewer cookie"
    session_cookie = cookies[session_name]
    assert session_cookie["domain"].lstrip(".") == "hub.localhost"
    # Host-only: never the main origin's domain, and never shared with it —
    # the whole point of the handoff is that the reader host cannot see the
    # main-origin session cookie by construction.
    assert "localhost" != session_cookie["domain"]
    assert not {"pub_hs", "__Host-pub_hs"} & cookies.keys(), (
        "the one-time handoff nonce cookie should be cleared after redemption"
    )


# ---------------------------------------------------------------------------
# Wave 2: live data, readership, audience rule
# ---------------------------------------------------------------------------

import re as _re

_TOKEN_RE = _re.compile(r'data-share="(?P<share>[^"]+)"\s+data-token="(?P<token>[^"]+)"')


def _extract_data_token(html: str) -> str:
    """Scrape the live-data token off the injected `<script>` tag (spec
    §2.3, `app/artifacts/pages.py::live_data_script_tag`) — the token is
    minted per response, never obtainable any other way for a real reader,
    so an E2E asserting the live-data contract has to get it the same way
    the document's own helper script does."""
    match = _TOKEN_RE.search(html)
    assert match, "no live-data <script> tag found — the artifact has no data_mode or the reader is not signed in"
    return match.group("token")


def _make_shared_data_identity(api: httpx.Client, *, group_ids: list[str] | None = None) -> str:
    """Create a service account and set its `artifact_audience` (Admin
    Live-data §Admin), returning its user id — the identity a `shared`-mode
    artifact's `data_identity_user_id` names."""
    slug = f"e2e-artifact-data-{int(time.time() * 1000)}"
    resp = api.post("/api/admin/service-accounts", json={"name": "E2E artifact data", "slug": slug})
    assert resp.status_code == 201, resp.text
    account_id = resp.json()["id"]
    audience_resp = api.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids or []},
    )
    assert audience_resp.status_code == 200, audience_resp.text
    return account_id


def _set_data_settings(api: httpx.Client, artifact_id: str, **fields) -> dict:
    resp = api.put(f"/api/artifacts/{artifact_id}/data-settings", json=fields)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_shared_refresh_stores_and_serves(artifacts_e2e, api, page):
    """`shared` mode: a refresh writes ONE snapshot every reader sees, and a
    reload of the document answers from the store rather than re-running
    SQL (spec §2.1, §2.3)."""
    _, reader_base = artifacts_e2e
    identity = _make_shared_data_identity(api)
    pub = _create_artifact(
        api,
        title="E2E Shared Live Data",
        markdown="# Shared dashboard\n\nSee the panel.",
        visibility="instance",
    )
    _set_data_settings(
        api,
        pub["id"],
        data_mode="shared",
        data_identity_user_id=identity,
        refresh_min_interval_s=60,
    )

    # A version's queries.json — published as a new version so the head
    # carries a manifest (LiveDataService.manifest re-reads it from the
    # STORED bundle, never trusts publish-time state).
    version_resp = api.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={
            "base_version": pub["head_version"],
            "markdown": "# Shared dashboard\n\nSee the panel.",
            "queries": [{"name": "one_row", "sql": "SELECT 1 AS x"}],
        },
    )
    assert version_resp.status_code in (200, 201), version_resp.text

    target = _reader_url(reader_base, pub["share_id"])
    _goto_through_sign_in_gate(page, target)  # instance visibility -> handoff, mints the viewer cookie + data token
    token = _extract_data_token(page.content())
    headers = {"Authorization": f"Bearer {token}"}
    req = page.context.request

    manifest_before = req.get(f"{reader_base}/p/{pub['share_id']}/data", headers=headers)
    assert manifest_before.status == 200, manifest_before.text()
    assert manifest_before.json()["mode"] == "shared"

    refresh = req.post(f"{reader_base}/p/{pub['share_id']}/data/refresh", headers=headers)
    assert refresh.status in (200, 202), refresh.text()
    job_id = refresh.json().get("job_id")
    if job_id:  # shared mode: the worker runs the queries, so poll the job first
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            job = req.get(f"{reader_base}/p/{pub['share_id']}/data/jobs/{job_id}", headers=headers)
            assert job.status == 200, job.text()
            if job.json()["status"] in ("done", "failed"):
                break
            time.sleep(1)
        assert job.json()["status"] == "done", job.text()

    snapshot = req.get(f"{reader_base}/p/{pub['share_id']}/data/one_row", headers=headers)
    assert snapshot.status == 200, snapshot.text()
    body = snapshot.json()
    assert body["row_count"] == 1
    assert body["rows"] == [[1]]
    refreshed_at_first = body["refreshed_at"]
    assert refreshed_at_first

    # Reload without re-querying: the manifest answers from the STORED
    # object, not a fresh SQL run — asserted by the `refreshed_at` staying
    # put across two plain reads with no refresh in between.
    snapshot_again = req.get(f"{reader_base}/p/{pub['share_id']}/data/one_row", headers=headers)
    assert snapshot_again.status == 200, snapshot_again.text()
    assert snapshot_again.json()["refreshed_at"] == refreshed_at_first

    # Every reader sees the SAME object — the manifest via the main-origin
    # caller-agnostic route agrees with what the reader host served.
    api_manifest = api.get(f"/api/artifacts/{pub['id']}/data")
    assert api_manifest.status_code == 200, api_manifest.text
    assert api_manifest.json()["snapshots"]["one_row"]["row_count"] == 1


#: A document that uses the live-data helper the way an author would: its
#: own script, running in the sandboxed (opaque-origin) document, calls
#: `Agnes.data` and `Agnes.refresh` and writes what it got into the page.
_LIVE_DOC_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>E2E live document</title></head>
<body>
<p id="rows">pending</p>
<button id="refresh" type="button">Refresh</button>
<p id="status">idle</p>
<script>
function load() {
  return Agnes.data("one_row").then(function (snap) {
    document.getElementById("rows").textContent = "rows:" + snap.row_count;
  }, function (err) {
    document.getElementById("rows").textContent = "error:" + (err.code || err.status || err.message);
  });
}
document.addEventListener("DOMContentLoaded", function () {
  if (!window.Agnes) { document.getElementById("rows").textContent = "no-helper"; return; }
  load();
  document.getElementById("refresh").addEventListener("click", function () {
    document.getElementById("status").textContent = "refreshing";
    Agnes.refresh().then(function (summary) {
      return load().then(function () {
        document.getElementById("status").textContent = "refreshed:" + summary.status;
      });
    }, function (err) {
      document.getElementById("status").textContent = "error:" + (err.code || err.status || err.message);
    });
  });
});
</script>
</body></html>
"""


def test_live_data_loads_and_refreshes_from_the_sandboxed_document(artifacts_e2e, api, page):
    """The browser-level contract of live data: the document runs sandboxed
    (opaque origin, so its fetches carry `Origin: null` and pre-flight
    because of the bearer token), and its OWN `Agnes.data` / `Agnes.refresh`
    calls must reach the reader host and be readable — not die on CORS or an
    `origin_not_allowed`. Everything here happens in the page; the test only
    reads what the document wrote."""
    _, reader_base = artifacts_e2e
    identity = _make_shared_data_identity(api)
    pub = _create_artifact(api, title="E2E Live In Browser", html=_LIVE_DOC_HTML, visibility="instance")
    _set_data_settings(
        api,
        pub["id"],
        data_mode="shared",
        data_identity_user_id=identity,
        refresh_min_interval_s=60,
    )
    version_resp = api.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={
            "base_version": pub["head_version"],
            "html": _LIVE_DOC_HTML,
            "queries": [{"name": "one_row", "sql": "SELECT 1 AS x"}],
        },
    )
    assert version_resp.status_code in (200, 201), version_resp.text

    refresh_statuses: list[int] = []
    console: list[str] = []
    page.on(
        "response",
        lambda response: refresh_statuses.append(response.status) if response.url.endswith("/data/refresh") else None,
    )
    page.on("console", lambda message: console.append(message.text))

    # Instance visibility: the handoff signs the browser in, then the
    # document loads with its data token. No snapshot exists yet, so the
    # document's first read must come back as a READABLE `no_snapshot` —
    # a CORS failure would surface as a bare fetch error with no code.
    page.goto(_reader_url(reader_base, pub["share_id"]), wait_until="load")
    page.wait_for_function("() => document.getElementById('rows').textContent !== 'pending'", timeout=30_000)
    first = page.inner_text("#rows")
    assert first == "error:no_snapshot", f"the document's own data read failed: {first!r}; console: {console}"

    page.click("#refresh")
    page.wait_for_function(
        "() => document.getElementById('status').textContent.startsWith('refreshed:')"
        " || document.getElementById('status').textContent.startsWith('error:')",
        timeout=90_000,
    )
    status = page.inner_text("#status")
    assert status == "refreshed:done", f"refresh from the document: {status!r}; console: {console}"
    assert refresh_statuses and all(code in (200, 202, 429) for code in refresh_statuses), refresh_statuses
    # `Agnes.refresh()` resolved only once the worker job had landed, so the
    # very next read sees the new snapshot.
    assert page.inner_text("#rows") == "rows:1"


_FORM_DOC_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>E2E Form Responses</title></head>
<body>
<form id="answers">
  <input id="name" value="Ada">
  <input id="team" value="Data">
  <button type="submit" id="send">Send answers</button>
</form>
<p id="log">0</p>
<script>
document.getElementById("answers").addEventListener("submit", function (event) {
  event.preventDefault();
  var log = document.getElementById("log");
  log.textContent = String(Number(log.textContent) + 1) + ":" + (event.submitter ? event.submitter.id : "none");
  Agnes.respond({title: "E2E", body: document.getElementById("name").value});
});
</script>
</body></html>
"""


def test_a_form_submit_button_opens_the_confirmation_window_and_enter_does_not(artifacts_e2e, api, page):
    _, reader_base = artifacts_e2e
    pub = _create_artifact(api, title="E2E Form Responses", html=_FORM_DOC_HTML, visibility="instance")
    resp = api.patch(f"/api/artifacts/{pub['id']}", json={"form_responses": True})
    assert resp.status_code == 200, resp.text

    _goto_through_sign_in_gate(page, _reader_url(reader_base, pub["share_id"]))
    page.wait_for_function("() => window.Agnes && window.Agnes.formResponses()", timeout=30_000)
    page.press("#name", "Enter")
    with page.expect_popup(timeout=10_000) as popup_info:
        page.click("#send")
    popup = popup_info.value
    popup.wait_for_function("() => document.body.innerText.includes('Ada')", timeout=30_000)
    assert popup.url.split("#")[0].endswith(f"/p/{pub['share_id']}/respond")
    assert page.inner_text("#log") == "1:send"


def test_viewer_refresh_not_stored_and_public_reader_refused(artifacts_e2e, api, page):
    """`viewer` mode caches per-reader, never stores an object (spec §2.1);
    a caller with no resolved instance identity is refused `sign_in_required`
    on the data routes even though they can read the document itself."""
    _, reader_base = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Viewer Live Data",
        markdown="# Per-reader report\n\nSee the panel.",
        visibility="public",
    )
    _set_data_settings(api, pub["id"], data_mode="viewer", refresh_min_interval_s=60)
    version_resp = api.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={
            "base_version": pub["head_version"],
            "markdown": "# Per-reader report\n\nSee the panel.",
            "queries": [{"name": "one_row", "sql": "SELECT 1 AS x"}],
        },
    )
    assert version_resp.status_code in (200, 201), version_resp.text

    # A public-link visitor with NO resolved instance identity reads the
    # document fine (public visibility) but gets nothing live-data related:
    # no token on the page (nothing to even suggest the channel — see
    # `_data_tail`'s docstring), and a bare call to the data routes with no
    # bearer credential at all is refused `sign_in_required`.
    target = _reader_url(reader_base, pub["share_id"])
    page.goto(target, wait_until="domcontentloaded")
    assert _TOKEN_RE.search(page.content()) is None, "an anonymous public reader must get no data token at all"

    anon_resp = page.context.request.get(f"{reader_base}/p/{pub['share_id']}/data")
    assert anon_resp.status == 403, anon_resp.text()
    assert anon_resp.json().get("error") == "sign_in_required"

    # Nothing was ever stored for `viewer` mode: the main-origin manifest
    # (caller-agnostic) has no snapshot to offer, by design — a `viewer`
    # result belongs to whoever ran it, never to a shared object.
    api_manifest = api.get(f"/api/artifacts/{pub['id']}/data")
    assert api_manifest.status_code == 200, api_manifest.text
    assert api_manifest.json()["snapshots"] == {}


def test_read_recorded_once_per_window(artifacts_e2e, api, page):
    """Readership (spec §3): opting in records at most one read per reader
    per artifact per 15-minute window; a second visit inside the window does
    not double the count."""
    _, reader_base = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Readership",
        markdown="# Readership\n\nDoes this get counted twice?",
        visibility="public",
    )
    patch = api.patch(f"/api/artifacts/{pub['id']}", json={"readership_enabled": True})
    assert patch.status_code == 200, patch.text

    target = _reader_url(reader_base, pub["share_id"])
    page.goto(target, wait_until="domcontentloaded")
    page.goto(target, wait_until="domcontentloaded")  # same window, same anonymous visitor

    reads = api.get(f"/api/artifacts/{pub['id']}/reads")
    assert reads.status_code == 200, reads.text
    summary = reads.json()["summary"]
    assert summary["anonymous"] == 1, summary


def test_raw_download_streams_as_an_attachment(artifacts_e2e, api):
    _, reader_base = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Download",
        markdown="# Download\n\nServed through the app, not a presigned URL.",
        visibility="public",
    )
    response = httpx.get(_reader_url(reader_base, pub["share_id"], "/raw?download=1"), follow_redirects=False)
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith("attachment; filename=")
    assert "Served through the app" in response.text


def test_a_reader_cannot_publish_and_the_proposal_routes_are_gone(artifacts_e2e, api):
    """Only Editors publish; the old proposal, invitation and guest routes
    answer 404/405 (external sharing is a public link)."""
    _, reader_base = artifacts_e2e
    pub = _create_artifact(api, title="E2E No Proposals", markdown="# Base\n\nOriginal content.", visibility="public")
    assert api.post(f"/api/artifacts/{pub['id']}/versions/1/promote", json={}).status_code in (404, 405)
    assert api.post(f"/api/artifacts/{pub['id']}/invitations", json={"name": "x"}).status_code in (404, 405)
    with httpx.Client(base_url=reader_base, timeout=30, verify=False) as reader:
        anon = reader.post(f"/p/{pub['share_id']}/versions", json={"markdown": "# x", "base_version": 1})
        assert anon.status_code in (404, 405), anon.text
        assert reader.post(f"/p/{pub['share_id']}/guest/session").status_code in (404, 405)
        # An anonymous public-link reader reads but never comments.
        comment = reader.post(
            f"/p/{pub['share_id']}/comments", json={"body": "hi"}, headers={"Accept": "application/json"}
        )
        assert comment.status_code == 403, comment.text


def test_audience_rule_refuses_oversharing(artifacts_e2e, api):
    """Admin (Live data → the service-account audience rule): sharing a
    `shared`-mode artifact with a group outside its backing account's
    `artifact_audience` is refused `409 audience_exceeded` — checked both at
    `PUT .../data-settings` time (mode switch) and at the sharing API."""
    identity = _make_shared_data_identity(api, group_ids=[])  # explicit "may serve no group"
    pub = _create_artifact(
        api,
        title="E2E Audience Rule",
        markdown="# Restricted dashboard\n\nSee the panel.",
        visibility="instance",
    )
    _set_data_settings(api, pub["id"], data_mode="shared", data_identity_user_id=identity)

    group_resp = api.post("/api/admin/groups", json={"name": f"e2e-artifact-audience-{int(time.time() * 1000)}"})
    assert group_resp.status_code == 201, group_resp.text
    group_id = group_resp.json()["id"]

    share_resp = api.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"group_ids": [group_id], "levels": {group_id: "read"}},
    )
    assert share_resp.status_code == 409, share_resp.text
    assert share_resp.json()["detail"]["error"] == "audience_exceeded"


# ---------------------------------------------------------------------------
# Compare modal: side by side without reader-host cookies
# ---------------------------------------------------------------------------


def _frame_text(page, frame_id: str, timeout_s: float = 20.0) -> str:
    """The body text of one compare frame, once its embed document has loaded."""
    deadline = time.monotonic() + timeout_s
    text = ""
    while time.monotonic() < deadline:
        handle = page.query_selector(f"#{frame_id}")
        frame = handle.content_frame() if handle else None
        if frame is not None and "/embed" in (frame.url or ""):
            try:
                text = frame.inner_text("body", timeout=2000)
            except _PlaywrightError:
                text = ""
            if text.strip():
                return text
        time.sleep(0.3)
    return text


def test_compare_side_by_side_renders_instance_only_without_reader_cookie(artifacts_e2e, api, page):
    """The modal on the MAIN origin (http://localhost) frames the reader host
    (https://hub.localhost) — two different sites, so the reader host's
    `pub_session` cookie would never ride into the frames. The modal mints
    one-time embed codes instead: both frames must show the document, not the
    embed gate's "sign in" notice, and no reader-host cookie may be set."""
    main_base, _ = artifacts_e2e
    pub = _create_artifact(
        api,
        title="E2E Compare Side By Side",
        markdown="# First draft\n\nAlpha paragraph for the older version.",
        visibility="instance",
    )
    second = api.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Second draft\n\nBeta paragraph for the newer version.", "base_version": 1},
    )
    assert second.status_code == 201, second.text

    page.goto(f"{main_base}/artifacts/{pub['id']}")
    page.click('[data-pub-action="compare"]')
    page.click("#pd-compare-tab-side")

    older = _frame_text(page, "pd-compare-frame-from")
    newer = _frame_text(page, "pd-compare-frame-to")
    assert "Alpha paragraph" in older, older
    assert "Beta paragraph" in newer, newer
    assert page.is_hidden("#pd-compare-gate")
    names = {c["name"] for c in page.context.cookies()}
    assert not {"pub_session", "__Host-pub_session"} & names, "the embed code must not mint a reader-host session"

    # Single use: the code the frame spent cannot be replayed.
    src = page.get_attribute("#pd-compare-frame-from", "src") or ""
    assert "?c=" in src
    replay = page.context.request.get(src, headers={"Accept": "text/html"})
    assert replay.status == 401


def test_detail_title_bar_pins_as_soon_as_the_title_scrolls_away(artifacts_e2e, api, page):
    main_base, _ = artifacts_e2e
    pub = _create_artifact(api, title="E2E Sticky Title", markdown="# Sticky", visibility="instance")

    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(f"{main_base}/artifacts/{pub['id']}")
    assert not page.evaluate("document.getElementById('pd-stickybar').classList.contains('is-visible')")

    page.evaluate(
        "window.scrollBy(0, document.querySelector('.detail-hero__title-row').getBoundingClientRect().bottom + 2)"
    )
    page.wait_for_function("document.getElementById('pd-stickybar').classList.contains('is-visible')")
    state = page.evaluate(
        """() => ({
            barTop: document.querySelector('.pd-stickybar__inner').getBoundingClientRect().top,
            sectionsTop: document.querySelector('.pd-sections-bar').getBoundingClientRect().top,
            inert: document.getElementById('pd-stickybar').inert,
        })"""
    )
    assert -8 <= state["barTop"] <= 1, state
    assert state["sectionsTop"] > 0, state
    assert state["inert"] is False, state
