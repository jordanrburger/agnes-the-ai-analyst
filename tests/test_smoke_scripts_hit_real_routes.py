"""The smoke gate may only assert on URLs the app really serves.

``scripts/smoke-test.sh`` decides whether ``release.yml`` re-points ``:stable`` (its
failure fires the auto-rollback), and ``scripts/ops/post-deploy-smoke-test.sh`` is the
operator's deploy gate. Both carried assertions on URLs that no route serves:

* ``GET /api/catalog``, where the catalog router serves ``/api/catalog/tables``;
* ``GET /api/marketplace.zip``, where the feed is ``GET /marketplace.zip``;
* ``POST /auth/email/request``, where the magic-link routes are
  ``/auth/email/send-link``, ``/send-link/web`` and ``/verify``.

The web router's ``GET /{full_path:path}`` catch-all answered every one of them (a 404,
or a 405 for the POST) and each check accepted exactly that answer, so none of them
could fail on a missing or renamed route. Nothing tied the script's string to the route
table, and the app's own tests use the real paths, so the checks stayed green for as
long as the routes had been gone.

This module is that tie. It reads every request URL out of both scripts and resolves it
against the real app, and it refuses any executable line that mentions 404 (what an unrouted
GET answers) unless it says why with a ``smoke-allow-404: <reason>`` comment.

Step 1b of ``smoke-test.sh`` needs a third check, because its answer to a missing route is not
a 404: a POST to a path nothing serves gets the catch-all's 405, and the probe's verdict block
once passed anything below 500. ``probe_verdict`` runs the script's own ``case "$DB_PROBE"``
block, so what it decides for each status is asserted on the shipped text.

The URL matcher is the leaf-route ``Match.FULL`` rule ``tests/test_scheduler_job_routes.py``
uses for the scheduler's job table (PR #2890); fold the two into one helper when both are on
``main``.
"""

from __future__ import annotations

import difflib
import re
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import pytest
from starlette.routing import Match, Route

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = ("scripts/smoke-test.sh", "scripts/ops/post-deploy-smoke-test.sh")

# Every request in the two scripts is `curl ... "$HOST/<path>"` (smoke-test.sh) or
# `curl ... "$AGNES_URL/<path>"` (post-deploy-smoke-test.sh).
_URL = re.compile(r'"\$\{?(?:HOST|AGNES_URL)\}?(?P<path>[^"]*)"')
_VERB = re.compile(r"(?<!\S)-X\s+(?P<verb>[A-Z]+)")
_BODY_FLAG = re.compile(r"(?<!\S)(?:-d|--data\S*|-F|--form\S*)(?=\s)")
_CURL = re.compile(r"\bcurl\b")
_404 = re.compile(r"\b404\b")
# The one way for a smoke script to mention 404 in code: say why, on the same line.
_ALLOW_404 = "smoke-allow-404:"


class Request(NamedTuple):
    script: str
    line: int
    verb: str
    path: str


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Shell commands with their ``\\`` continuations joined, each with its first physical line."""
    lines: list[tuple[int, str]] = []
    buf, start = "", 0
    for number, raw in enumerate(text.splitlines(), 1):
        if not buf:
            start = number
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1] + " "
            continue
        lines.append((start, buf + raw))
        buf = ""
    if buf:
        lines.append((start, buf))
    return lines


def requests_in(script: str, text: str) -> tuple[list[Request], list[str]]:
    """``(requests, unreadable)`` for one script's text.

    ``unreadable`` names every ``curl`` this cannot turn into a (verb, path). A guard that
    skips what it cannot parse guards nothing, so the tests below fail on any entry rather
    than dropping it.
    """
    found: list[Request] = []
    unreadable: list[str] = []
    for number, line in _logical_lines(text):
        if line.lstrip().startswith("#") or not _CURL.search(line):
            continue
        paths = [m.group("path") for m in _URL.finditer(line)]
        if not paths or any("$" in p for p in paths):
            unreadable.append(f"{script}:{number}: {line.strip()[:110]}")
            continue
        explicit = _VERB.search(line)
        verb = explicit.group("verb") if explicit else ("POST" if _BODY_FLAG.search(line) else "GET")
        found.extend(Request(script, number, verb, urlsplit(p).path or "/") for p in paths)
    return found, unreadable


def treats_404_as_an_answer(text: str) -> list[tuple[int, str]]:
    """``(line, code)`` for every executable line that mentions 404 without saying why.

    Textual on purpose: ``=~ ^(200|404)$``, a ``case`` arm and ``[ "$C" = "404" ]`` all mean "a
    missing route is fine", and a rule that parsed only one of those shapes would be sidestepped by
    writing another, whereas the literal 404 has to appear in each. It does NOT catch a pattern that
    accepts 404 without spelling it (``^(200|4[0-9]{2})$``): this is a ratchet against re-adding the
    shape that hid the bug, not a proof. A 404 that IS expected (a probe that reports SKIP when the
    handler never ran) carries ``smoke-allow-404: <reason>`` so the exception is written down where a
    reviewer sees it.
    """
    hits: list[tuple[int, str]] = []
    for number, line in _logical_lines(text):
        if line.lstrip().startswith("#") or _ALLOW_404 in line or not _404.search(line):
            continue
        hits.append((number, line.strip()[:110]))
    return hits


_PROBE_BLOCK = re.compile(r'^case "\$DB_PROBE" in\n.*?^esac$', re.DOTALL | re.MULTILINE)
_BASH = shutil.which("bash") or "bash"


def probe_verdict(script_text: str, status: str) -> str:
    """What step 1b decides for an HTTP ``status``: ``pass``, ``fail``, ``skip``, or ``silent``.

    Runs the script's own ``case "$DB_PROBE" in ... esac`` block under bash with ``check`` stubbed,
    so the shipped text is what is judged rather than a copy of it. ``silent`` (no arm matched) and
    ``other`` are verdicts too: a status the block does not speak for must not read as a pass.
    """
    block = _PROBE_BLOCK.search(script_text)
    assert block, 'the `case "$DB_PROBE" in ... esac` block is gone or has moved; update _PROBE_BLOCK'
    program = f'check() {{ echo "check|$1|$2"; }}\nDB_PROBE={status}\n{block.group(0)}\n'
    result = subprocess.run([_BASH, "-c", program], capture_output=True, text=True, timeout=30, check=True)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return "silent"
    if len(lines) > 1:
        return "other"
    line = lines[0]
    if line.startswith("check|"):
        return "pass" if line.endswith("|true") else "fail"
    return "skip" if line.strip().startswith("SKIP") else "other"


def _leaf_routes(app) -> list[Route]:
    """Routes that name one path. A ``Mount`` matches by prefix, so it would accept any typo
    beneath it, and the web router's ``GET /{full_path:path}`` catch-all FULLY matches every
    GET path (it is what turns a wrong-verb POST into a 405), so counting either would let a
    dead URL pass."""
    return [r for r in app.routes if isinstance(r, Route) and not r.path.startswith("/{")]


def _serves(app, verb: str, path: str) -> bool:
    from app.web.spa import match_spa_route

    scope = {"type": "http", "method": verb, "path": path, "root_path": "", "headers": []}
    listed_page = verb == "GET" and match_spa_route(path) is not None
    return listed_page or any(route.matches(scope)[0] is Match.FULL for route in _leaf_routes(app))


def _did_you_mean(app, verb: str, path: str) -> str:
    known = sorted({r.path for r in _leaf_routes(app) if verb in (r.methods or ())})
    near = difflib.get_close_matches(path, known, n=3, cutoff=0.6)
    return f" (did you mean {', '.join(near)}?)" if near else ""


def _read(script: str) -> str:
    return (REPO / script).read_text()


# ---------------------------------------------------------------------------
# The guard itself, on the real scripts and the real app
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_url_a_smoke_script_requests_is_a_route_the_app_serves(shared_app, script):
    requests, _ = requests_in(script, _read(script))
    dead = [
        f"{r.script}:{r.line}: {r.verb} {r.path}{_did_you_mean(shared_app, r.verb, r.path)}"
        for r in requests
        if not _serves(shared_app, r.verb, r.path)
    ]
    assert not dead, (
        "smoke checks that request a URL no route serves. The web catch-all answers such a request "
        "with a 404 (405 for a POST), and a check that accepts that answer cannot fail on a missing or "
        "renamed route, so it is green by construction:\n  " + "\n  ".join(dead)
    )


@pytest.mark.parametrize("script", SCRIPTS)
def test_no_smoke_check_treats_a_404_as_an_answer(script):
    hits = treats_404_as_an_answer(_read(script))
    assert not hits, (
        "smoke script lines that mention 404. An unrouted GET answers 404, so a check that accepts it "
        "passes when the route it exists to watch has been removed or renamed. Accept only what the route "
        "really answers. If a 404 really is expected on a line (a probe that reports SKIP because the "
        "handler never ran), say why with a `# smoke-allow-404: <reason>` comment on that line:\n  "
        + "\n  ".join(f"{script}:{n}: {code}" for n, code in hits)
    )


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_curl_in_a_smoke_script_is_one_the_guard_can_read(script):
    _, unreadable = requests_in(script, _read(script))
    assert not unreadable, (
        "curl invocations the URL guard cannot resolve to a (verb, path). Either the URL is not written "
        '`"$HOST/literal/path"` / `"$AGNES_URL/literal/path"`, or it carries a shell variable; extend '
        "`requests_in` (map the variable to its route template) rather than leaving the call unchecked:\n  "
        + "\n  ".join(unreadable)
    )


def test_the_guard_sees_the_requests_it_exists_to_check():
    """Not vacuous: the extractor finds calls both scripts are known to make."""
    smoke = {(r.verb, r.path) for r in requests_in(SCRIPTS[0], _read(SCRIPTS[0]))[0]}
    deploy = {(r.verb, r.path) for r in requests_in(SCRIPTS[1], _read(SCRIPTS[1]))[0]}
    assert {("GET", "/api/health"), ("POST", "/auth/bootstrap"), ("POST", "/api/query")} <= smoke
    assert {("GET", "/api/health"), ("POST", "/api/query")} <= deploy


# ---------------------------------------------------------------------------
# Controls: a guard that can never say no guards nothing
# ---------------------------------------------------------------------------


def _toy_app():
    """The shape that hid the bug: a real route, plus the web router's catch-all."""
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/api/catalog/tables")
    def _tables():
        return {}

    @app.post("/auth/email/send-link")
    def _send_link():
        return {}

    @app.get("/{full_path:path}")
    def _catch_all(full_path: str):
        return {}

    return app


def test_the_matcher_does_not_count_the_catch_all_as_serving_a_url():
    app = _toy_app()
    assert _serves(app, "GET", "/api/catalog/tables")
    assert _serves(app, "POST", "/auth/email/send-link")
    assert not _serves(app, "GET", "/api/catalog")  # only the catch-all would answer this
    assert not _serves(app, "GET", "/api/marketplace.zip")
    assert not _serves(app, "POST", "/auth/email/request")  # the wrong-verb POST the catch-all turns into a 405
    assert not _serves(app, "GET", "/auth/email/send-link")  # right path, wrong verb


def test_the_matcher_can_say_no_on_the_real_app(shared_app):
    assert _serves(shared_app, "GET", "/api/health")
    assert not _serves(shared_app, "GET", "/api/__no_such_route__")


def test_a_failure_names_the_route_that_was_probably_meant():
    assert "/api/catalog/tables" in _did_you_mean(_toy_app(), "GET", "/api/catalog")


def test_the_extractor_reads_the_shapes_the_scripts_use():
    text = (
        'CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$HOST/auth/email/send-link" \\\n'
        '  -H "Content-Type: application/json" \\\n'
        "  -d '{}' 2>/dev/null || echo 000)\n"
        'BODY=$(curl -sf "$AGNES_URL/api/health?verbose=1" | python3 -c "...")\n'
        'curl -s "${HOST}/api/version" -d x=1\n'
        '# curl -s "$HOST/api/commented-out"\n'
    )
    found, unreadable = requests_in("s.sh", text)
    assert [(r.line, r.verb, r.path) for r in found] == [
        (1, "POST", "/auth/email/send-link"),
        (4, "GET", "/api/health"),
        (5, "POST", "/api/version"),  # a body flag without -X is a POST
    ]
    assert unreadable == []


def test_the_extractor_refuses_to_skip_a_url_it_cannot_read():
    _, unreadable = requests_in("s.sh", 'curl -s "$HOST/api/things/$ID"\ncurl -s "$OTHER/api/x"\n')
    assert len(unreadable) == 2


def test_the_404_rule_flags_every_shape_that_accepts_a_404():
    for line in (
        'if [[ "$C" =~ ^(200|404)$ ]]; then',
        'if [[ "$C" =~ ^(200|304|404)$ ]]; then',
        '    404) echo "gone is fine" ;;',
        'if [ "$C" = "404" ]; then',
        'if [ "$C" -eq 404 ]; then',
        "curl -s -o /dev/null -w '%{http_code}' \\\n  \"$HOST/x\" | grep -q 404",
    ):
        assert treats_404_as_an_answer(line), line


def test_the_404_rule_lets_through_what_is_not_an_answer():
    assert treats_404_as_an_answer('if [[ "$C" =~ ^(200|403)$ ]]; then') == []
    assert treats_404_as_an_answer('if [[ "$C" =~ ^(200|202)$ ]]; then') == []
    assert treats_404_as_an_answer('# was [[ "$C" =~ ^(200|404)$ ]] before') == []
    assert treats_404_as_an_answer('echo "HTTP 4040 is not a status"') == []
    # A 404 that is expected says so, on the same line.
    assert treats_404_as_an_answer("404) echo SKIP ;;  # smoke-allow-404: the handler never ran") == []


# ---------------------------------------------------------------------------
# Step 1b's verdict: the same hole, at run time
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "verdict"),
    [
        ("200", "pass"),  # the handler ran and looked the address up
        ("404", "skip"),  # the magic-link door is off: the provider gate answered before the handler
        ("405", "fail"),  # what the catch-all answers a POST to a path with no route: the route is gone
        ("422", "fail"),  # the request no longer matches the handler's model, so it is not being exercised
        ("429", "fail"),
        ("301", "fail"),  # nothing may go unjudged: a status no arm names must not read as a pass either
        ("204", "fail"),
        ("500", "fail"),
        ("503", "fail"),
        ("000", "fail"),  # curl could not connect
    ],
)
def test_the_db_probe_passes_only_on_a_200_and_only_skips_on_a_404(status, verdict):
    assert probe_verdict(_read(SCRIPTS[0]), status) == verdict


def test_the_probe_helper_can_tell_the_old_verdict_block_from_the_new():
    """The block as it was: anything below 500 passed, so a removed route (405) read as healthy."""
    old = 'case "$DB_PROBE" in\n    5*|000) check "x" "false" ;;\n    *)      check "y" "true" ;;\nesac'
    assert probe_verdict(old, "405") == "pass"
    assert probe_verdict(old, "500") == "fail"
    silent = 'case "$DB_PROBE" in\n    500) check "x" "false" ;;\nesac'
    assert probe_verdict(silent, "200") == "silent"
