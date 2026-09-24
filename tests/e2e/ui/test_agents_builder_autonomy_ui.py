"""Browser E2E: the /agents builder's autonomy sections (6-10), clicked
through like a user would.

Sections under test (``app/web/static/js/agents_autonomy.js``, §H of
``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``):
Triggers · Unattended approvals · Credentials · Execution · Runs.

Every assertion is on the DOM and on the API the page talks to; screenshots
are a by-product for a human reviewer. Browser console errors, uncaught page
errors and unexpected failed requests fail the test.

HOW TO RUN
----------
Gated by ``AGNES_E2E_UI=1``; without it the module skips. It does NOT start
anything — point it at a server that is already up:

``AGNES_E2E_UI_URL``       the Agnes base URL (default ``http://127.0.0.1:9100``).
                           The server must run with ``LOCAL_DEV_MODE=1`` (every
                           request is the admin ``dev@localhost``), the Postgres
                           app-state backend (``DATABASE_URL``), a vault key
                           (``AGNES_VAULT_KEY``), ``AGNES_CHAT_ENABLED=true`` and
                           ``AGNES_AGENT_INBOUND_TRIGGERS_ENABLED=true``, and an
                           ``instance.yaml`` (``CONFIG_DIR``) holding::

                               agents:
                                 execution:
                                   allowed_templates: ["coding"]
                                   allowed_egress_hosts: ["*.github.com", "pypi.org"]
                                   max_turns_ceiling: 50
                                   tool_timeout_s_ceiling: 600
                                   run_budget_usd_ceiling: 5

``AGNES_E2E_UI_MOCK_MCP``  the URL the SERVER dials for
                           ``tests/e2e/mock_github_mcp.py``'s ``/mcp`` endpoint
                           (default ``http://127.0.0.1:18765/mcp``); the test
                           registers it as a bearer, shared MCP source.
``AGNES_E2E_UI_SHOTS``     directory for screenshots (default: pytest tmp dir).
``AGNES_E2E_UI_CHROMIUM``  Chromium executable (default: Playwright's own).

Example (one shell, Postgres in docker)::

    docker run -d --name uie2e-pg -e POSTGRES_USER=agnes -e POSTGRES_PASSWORD=agnes \\
        -e POSTGRES_DB=agnes -p 127.0.0.1:55433:5432 postgres:16-alpine
    export DATABASE_URL=postgresql+psycopg://agnes:agnes@127.0.0.1:55433/agnes
    alembic upgrade head
    MOCK_MCP_PORT=18765 python tests/e2e/mock_github_mcp.py &
    CONFIG_DIR=<dir with the instance.yaml above> DATA_DIR=<scratch> \\
      LOCAL_DEV_MODE=1 TESTING=1 AGNES_CHAT_ENABLED=true \\
      AGNES_AGENT_INBOUND_TRIGGERS_ENABLED=true \\
      AGNES_VAULT_KEY=$(python -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())') \\
      uvicorn app.main:app --host 127.0.0.1 --port 9100 &
    AGNES_E2E_UI=1 pytest tests/e2e/ui/test_agents_builder_autonomy_ui.py -v -p no:randomly

The tests share one agent and run in file order (they build on each other).
There is no LLM and no sandbox: a fired trigger's run stays queued or fails,
and the Runs panel is asserted to show it either way.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("AGNES_E2E_UI"), reason="browser E2E of the agents builder — set AGNES_E2E_UI=1"
)

BASE = os.environ.get("AGNES_E2E_UI_URL", "http://127.0.0.1:9100").rstrip("/")
MOCK_MCP = os.environ.get("AGNES_E2E_UI_MOCK_MCP", "http://127.0.0.1:18765/mcp")

#: Throwaway values for this test stack only.
GIT_TOKEN = "ghp_e2e-ui-git-token-never-shown"
GIT_TOKEN_2 = "ghp_e2e-ui-git-token-replaced"
MCP_TOKEN = "e2e-ui-agent-mcp-token"
GITHUB_SECRET = "e2e-ui-github-webhook-secret-0123"

#: Console noise that is the sandbox's, not the page's: the harness proxy
#: re-signs TLS, so any third-party asset (fonts) fails certificate checks.
_IGNORED_CONSOLE = (re.compile(r"ERR_CERT_AUTHORITY_INVALID"), re.compile(r"ERR_TUNNEL_CONNECTION_FAILED"))


# ---------------------------------------------------------------------------
# plumbing
# ---------------------------------------------------------------------------


def _http(method: str, path: str, body: Any = None, headers: dict | None = None, raw: bytes | None = None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=dict(headers or {}))
    if body is not None and raw is None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
            return resp.status, (json.loads(payload) if payload else None)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            return exc.code, json.loads(payload or b"null")
        except json.JSONDecodeError:
            return exc.code, payload.decode("utf-8", "replace")


def _ok(resp, *expected: int):
    status, body = resp
    assert status in (expected or (200,)), f"unexpected {status}: {body!r}"
    return body


def _fire(trigger_id: str, secret: str, payload: dict, *, event: str, delivery: str, good: bool = True):
    body = json.dumps(payload).encode()
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest() if good else "00" * 32
    return _http(
        "POST",
        f"/api/v1/triggers/{trigger_id}/fire",
        raw=body,
        headers={
            "Content-Type": "application/json",
            "X-Agnes-Signature": "sha256=" + sig,
            "X-Agnes-Timestamp": ts,
            "X-Agnes-Event": event,
            "X-Agnes-Delivery": delivery,
        },
    )


class Browser:
    """One page for the whole module, with console/network error capture."""

    def __init__(self, shots: Path):
        from playwright.sync_api import sync_playwright

        self.shots = shots
        self._pw = sync_playwright().start()
        exe = os.environ.get("AGNES_E2E_UI_CHROMIUM") or None
        self.browser = self._pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        self.ctx = self.browser.new_context(viewport={"width": 1400, "height": 1000})
        self.ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
        self.page = self.ctx.new_page()
        self.problems: list[str] = []
        #: Responses a scenario provokes on purpose (a refused save); popped as seen.
        self.expected_http: list[tuple[int, str]] = []
        self.page.on("console", self._on_console)
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.on("response", self._on_response)

    def _on_console(self, msg) -> None:
        if msg.type != "error":
            return
        if any(p.search(msg.text) for p in _IGNORED_CONSOLE):
            return
        # A 4xx we provoked on purpose also logs "Failed to load resource".
        if "Failed to load resource" in msg.text and "status of 4" in msg.text:
            return
        self.problems.append(f"console: {msg.text}")

    def _on_response(self, resp) -> None:
        if resp.status < 400 or not resp.url.startswith(BASE):
            return
        for i, (status, frag) in enumerate(self.expected_http):
            if resp.status == status and frag in resp.url:
                del self.expected_http[i]
                return
        self.problems.append(f"http {resp.status} {resp.request.method} {resp.url}")

    def expect_http(self, status: int, frag: str) -> None:
        self.expected_http.append((status, frag))

    def shot(self, name: str, locator=None) -> None:
        path = str(self.shots / f"{name}.png")
        if locator is not None:
            locator.scroll_into_view_if_needed()
            locator.screenshot(path=path)
        else:
            self.page.screenshot(path=path)

    def take_problems(self) -> list[str]:
        out, self.problems = self.problems, []
        return out

    def close(self) -> None:
        self.ctx.close()
        self.browser.close()
        self._pw.stop()


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    shots = Path(os.environ.get("AGNES_E2E_UI_SHOTS") or tmp_path_factory.mktemp("agents-ui-shots"))
    shots.mkdir(parents=True, exist_ok=True)
    status, _ = _http("GET", "/api/version")
    if status != 200:
        pytest.skip(f"no Agnes server at {BASE}")
    b = Browser(shots)
    yield b
    b.close()


@pytest.fixture(scope="module")
def world(ui) -> dict:
    """The mock MCP source (bearer, shared) with one mutating and one read
    tool granted to Everyone — what Credentials and Approvals list."""
    groups = _ok(_http("GET", "/api/admin/groups"))
    everyone = next(g["id"] for g in groups if g["name"] == "Everyone")
    name = f"mockgh{uuid.uuid4().hex[:6]}"
    src = _ok(
        _http(
            "POST",
            "/api/admin/mcp-sources",
            {"name": name, "transport": "http", "url": MOCK_MCP, "auth_method": "bearer", "scope": "shared"},
        ),
        201,
    )
    _ok(_http("PUT", f"/api/admin/mcp-sources/{src['id']}/secret", {"value": "e2e-ui-owner-token"}), 204)
    tools = {}
    for tool, mutating in (("create_pull_request", True), ("get_issue", False)):
        created = _ok(
            _http(
                "POST",
                "/api/admin/mcp-tools",
                {
                    "source_id": src["id"],
                    "original_name": tool,
                    "exposed_name": tool,
                    "mode": "passthrough",
                    "mutating": mutating,
                    "description": tool,
                    "input_schema": {"type": "object", "properties": {}},
                },
            ),
            201,
        )
        _ok(
            _http(
                "POST",
                f"/api/admin/mcp-tools/{created['tool_id']}/grants",
                {"group_id": everyone, "allow_mutating": mutating},
            )
        )
        tools[tool] = created["tool_id"]
    return {"source_id": src["id"], "source_name": name, "tools": tools, "state": {}}


# ---------------------------------------------------------------------------
# page helpers
# ---------------------------------------------------------------------------


def _dismiss_tour(page) -> None:
    from playwright.sync_api import TimeoutError as PWTimeout

    btn = page.get_by_role("button", name="Got it")
    for _ in range(3):
        try:
            btn.first.wait_for(state="visible", timeout=1500)
        except PWTimeout:
            return
        btn.first.click()
        page.wait_for_timeout(200)


def _open_builder(ui: Browser, agent_id: str) -> None:
    ui.page.goto(f"{BASE}/agents?open={agent_id}")
    ui.page.wait_for_selector('[data-sec="runs"]', timeout=20_000)
    _dismiss_tour(ui.page)
    # Every panel has finished its first load once no summary reads "…".
    ui.page.wait_for_function(
        """() => ['triggers','approvals','credentials','execution','runs'].every(k => {
             const s = document.querySelector('[data-sec="' + k + '"] .ag-sec-sum');
             return s && s.textContent.trim() && s.textContent.trim() !== '…';
           })""",
        timeout=20_000,
    )


def _sec(ui: Browser, key: str):
    return ui.page.locator(f'[data-sec="{key}"]')


def _expand(ui: Browser, key: str):
    sec = _sec(ui, key)
    if "collapsed" in (sec.get_attribute("class") or ""):
        sec.locator(f'[data-ag-toggle-sec="{key}"]').click()
    ui.page.wait_for_function(
        f"""() => !document.querySelector('[data-sec="{key}"]').classList.contains('collapsed')"""
    )
    return sec


def _summary(ui: Browser, key: str) -> str:
    return _sec(ui, key).locator(".ag-sec-sum").inner_text().strip()


def _confirm_modal(page, confirm_text: str) -> None:
    btn = page.get_by_role("dialog").get_by_role("button", name=confirm_text)
    btn.wait_for(state="visible", timeout=5000)
    btn.click()


def _assert_clean(ui: Browser) -> None:
    problems = ui.take_problems()
    assert not problems, "browser problems:\n" + "\n".join(problems)


# ---------------------------------------------------------------------------
# 1. create + render
# ---------------------------------------------------------------------------


def test_01_new_agent_shows_the_autonomy_sections(ui, world):
    page = ui.page
    page.goto(f"{BASE}/agents")
    page.wait_for_selector("[data-ag-new]", timeout=20_000)
    _dismiss_tour(page)
    page.click("[data-ag-new]")
    page.wait_for_url(re.compile(r"[?&]open="), timeout=20_000)
    agent_id = re.search(r"open=([^&]+)", page.url).group(1)
    world["state"]["agent_id"] = agent_id
    agent = _ok(_http("GET", f"/api/v1/agents/{agent_id}"))
    world["state"]["slug"] = agent["slug"]

    _open_builder(ui, agent_id)
    keys = page.eval_on_selector_all("[data-sec]", "els => els.map(e => e.getAttribute('data-sec'))")
    auto = ["triggers", "approvals", "credentials", "execution", "runs"]
    assert [k for k in keys if k in auto] == auto, keys
    # Numbered 6-10, right after Schedules and before Boundaries.
    assert keys.index("triggers") == keys.index("schedules") + 1
    assert keys.index("boundaries") == keys.index("runs") + 1
    nums = [_sec(ui, k).locator(".ag-sec-no").first.inner_text().strip() for k in auto]
    assert nums == ["6", "7", "8", "9", "10"], nums
    assert _summary(ui, "triggers") == "None yet"
    assert _summary(ui, "approvals") == "Always asks"
    assert _summary(ui, "credentials") == "Uses yours"
    assert _summary(ui, "execution") == "Defaults"
    assert _summary(ui, "runs") == "None yet"
    ui.shot("01-sections-collapsed", page.locator(".ag-sec[data-sec='schedules']").locator("xpath=.."))
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 2. credentials
# ---------------------------------------------------------------------------


def test_02_credentials_git_and_mcp(ui, world):
    page = ui.page
    agent_id = world["state"]["agent_id"]
    sec = _expand(ui, "credentials")
    body = sec.locator('[data-aa-body="credentials"]')

    # -- git credential: bad pattern first → readable error, nothing stored.
    body.locator('[data-aa-cred-kind="git"]').click()
    chip_in = body.locator('[data-aa-chip-in="cred.repos"]')
    chip_in.fill("acme-no-slash")
    chip_in.press("Enter")
    body.locator('[data-aa-cred-field="value"]').fill(GIT_TOKEN)
    ui.expect_http(422, "/credentials/git/")
    ui.expect_http(400, "/credentials/git/")
    body.locator("[data-aa-cred-save]").click()
    err = body.locator('[data-aa-err="credentials"]')
    err.wait_for(state="visible")
    err_text = err.inner_text().strip()
    ui.shot("02a-credentials-invalid-repo", sec)
    assert err_text and "HTTP" not in err_text and "{" not in err_text, err_text
    assert "acme-no-slash" in err_text and "owner/repo" in err_text, err_text
    ui.expected_http.clear()
    # The value field is cleared after a failed save (never kept around).
    assert body.locator('[data-aa-cred-field="value"]').input_value() == ""

    # -- remove the bad chip, add good ones, store.
    body.locator('[data-aa-chip-rm="cred.repos"]').first.click()
    chip_in = body.locator('[data-aa-chip-in="cred.repos"]')
    chip_in.fill("acme/*")
    chip_in.press("Enter")
    chip_in = body.locator('[data-aa-chip-in="cred.repos"]')
    chip_in.fill("acme/api")
    body.locator('[data-aa-chip-add="cred.repos"]').click()
    chips = body.locator(".aa-chip").all_inner_texts()
    assert [c.replace("×", "").strip() for c in chips] == ["acme/*", "acme/api"], chips
    body.locator('[data-aa-cred-field="value"]').fill(GIT_TOKEN)
    body.locator("[data-aa-cred-save]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-sec="credentials"] .ag-sec-sum').textContent.trim() === '1 held'"""
    )
    row = body.locator(".ag-rows .ag-row").first
    assert "github.com" in row.inner_text()
    assert "Git host" in row.text_content()
    assert row.locator("code").all_inner_texts() == ["acme/*", "acme/api"]
    html = page.content()
    assert GIT_TOKEN not in html, "credential value leaked into the DOM"
    listed = _ok(_http("GET", f"/api/v1/agents/{agent_id}/credentials"))
    assert GIT_TOKEN not in json.dumps(listed)
    ui.shot("02b-credentials-git-stored", sec)

    # -- Replace inline: new token + one extra repo.
    row.locator("[data-aa-cred-replace]").click()
    rep_val = body.locator('[data-aa-rep-field="value"]')
    rep_val.wait_for(state="visible")
    assert page.evaluate("document.activeElement.getAttribute('data-aa-rep-field')") == "value"
    rep_val.fill(GIT_TOKEN_2)
    rep_chip = body.locator('[data-aa-chip-in="credrep.repos"]')
    rep_chip.fill("acme/web")
    rep_chip.press("Enter")
    assert page.locator('[data-aa-rep-field="value"]').input_value() == GIT_TOKEN_2, (
        "adding a repo chip in the Replace form wiped the typed token"
    )
    ui.shot("02c-credentials-replace-form", sec)
    body.locator("[data-aa-rep-save]").click()
    page.wait_for_function(
        """() => !document.querySelector('[data-aa-rep-field="value"]') &&
                 [...document.querySelectorAll('[data-aa-body="credentials"] .ag-rows code')].length === 3"""
    )
    assert body.locator(".ag-rows .ag-row").first.locator("code").all_inner_texts() == [
        "acme/*",
        "acme/api",
        "acme/web",
    ]
    assert GIT_TOKEN_2 not in page.content()

    # -- MCP-source credential. A builder-made agent narrows its connections
    #    and the builder has no editor for them, so the source is not offered
    #    (it would only earn 409 source_not_in_agent_scope) and the hint says why.
    body.locator('[data-aa-cred-kind="mcp_source"]').click()
    assert body.locator(f'[data-aa-cred-field="source"] option[value="{world["source_id"]}"]').count() == 0
    assert "outside this agent’s connection scope" in body.inner_text()
    ui.shot("02d0-credentials-source-out-of-scope", sec)
    _ok(
        _http(
            "PUT",
            f"/api/v1/agents/{agent_id}/scope",
            {"items": [{"item_type": "connection", "item_id": world["source_id"]}]},
        )
    )
    _open_builder(ui, agent_id)
    sec = _expand(ui, "credentials")
    body = sec.locator('[data-aa-body="credentials"]')
    body.locator('[data-aa-cred-kind="mcp_source"]').click()
    select = body.locator('[data-aa-cred-field="source"]')
    options = select.locator("option").all_inner_texts()
    assert world["source_name"] in options, options
    select.select_option(world["source_id"])
    body.locator('[data-aa-cred-field="value"]').fill(MCP_TOKEN)
    body.locator("[data-aa-cred-save]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-sec="credentials"] .ag-sec-sum').textContent.trim() === '2 held'"""
    )
    kinds = body.locator(".ag-rows .ag-row .ag-kind").all_text_contents()
    assert sorted(kinds) == ["Git host", "MCP source"], kinds
    assert MCP_TOKEN not in page.content()
    # The bound source is no longer offered for a second credential.
    assert world["source_id"] not in (
        body.locator('[data-aa-cred-field="source"] option').evaluate_all("os => os.map(o => o.value)")
        if body.locator('[data-aa-cred-field="source"]').count()
        else []
    )
    ui.shot("02d-credentials-both", sec)

    # -- Remove the git one (confirm modal); cancel first, then confirm.
    git_row = body.locator(".ag-rows .ag-row", has_text="Git host")
    git_row.locator("[data-aa-cred-del]").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    assert _summary(ui, "credentials") == "2 held"
    git_row.locator("[data-aa-cred-del]").click()
    ui.shot("02e-credentials-remove-modal")
    _confirm_modal(page, "Remove credential")
    page.wait_for_function(
        """() => document.querySelector('[data-sec="credentials"] .ag-sec-sum').textContent.trim() === '1 held'"""
    )
    listed = _ok(_http("GET", f"/api/v1/agents/{agent_id}/credentials"))["data"]
    assert [r["kind"] for r in listed] == ["mcp_source"], listed
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 3. unattended approvals
# ---------------------------------------------------------------------------


def test_03_unattended_approvals(ui, world):
    page = ui.page
    agent_id = world["state"]["agent_id"]
    sec = _expand(ui, "approvals")
    body = sec.locator('[data-aa-body="approvals"]')
    group = body.locator(".aa-group", has_text=world["source_name"])
    group.wait_for(state="visible")
    names = group.locator(".ag-row .ag-row-name").all_inner_texts()
    assert any("create_pull_request" in n and "mutating" in n for n in names), names
    assert any("get_issue" in n and "mutating" not in n for n in names), names
    assert "allow_mutating" in body.inner_text()
    save = body.locator("[data-aa-appr-save]")
    assert save.is_disabled()

    pr_key = f"tool:{world['tools']['create_pull_request']}"
    body.locator(f'[data-aa-appr="{pr_key}"]').click()
    assert body.locator(f'[data-aa-appr="{pr_key}"]').get_attribute("aria-pressed") == "true"
    assert not body.locator("[data-aa-appr-save]").is_disabled()
    assert _summary(ui, "approvals") == "1 approved"
    ui.shot("03a-approvals-one-tool", group)
    body.locator("[data-aa-appr-save]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-aa-appr-save]') && document.querySelector('[data-aa-appr-save]').disabled
               && !/Saving/.test(document.querySelector('[data-aa-appr-save]').textContent)"""
    )
    assert _ok(_http("GET", f"/api/v1/agents/{agent_id}/tool-approvals"))["approvals"] == [pr_key]

    # Source-wide toggle: covers every tool of the source.
    src_key = f"source:{world['source_id']}"
    src_btn = body.locator(f'[data-aa-appr="{src_key}"]')
    assert src_btn.count() == 1, "no 'All tools of this source' toggle"
    src_btn.click()
    issue_btn = body.locator(f'[data-aa-appr="tool:{world["tools"]["get_issue"]}"]')
    assert issue_btn.is_disabled() and "Via source" in issue_btn.inner_text()
    body.locator("[data-aa-appr-save]").click()
    page.wait_for_function("""() => document.querySelector('[data-aa-appr-save]').disabled""")
    saved = _ok(_http("GET", f"/api/v1/agents/{agent_id}/tool-approvals"))["approvals"]
    assert sorted(saved) == sorted([pr_key, src_key]), saved
    ui.shot("03b-approvals-source-wide", body.locator(".aa-group", has_text=world["source_name"]))

    # Persisted across a reload.
    _open_builder(ui, agent_id)
    sec = _expand(ui, "approvals")
    body = sec.locator('[data-aa-body="approvals"]')
    assert body.locator(f'[data-aa-appr="{src_key}"]').get_attribute("aria-pressed") == "true"
    assert _summary(ui, "approvals") == "2 approved"
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 4. triggers
# ---------------------------------------------------------------------------


def _create_trigger_via_ui(ui: Browser, *, name: str, verifier: str, prompt: str, events: list[str], secret: str = ""):
    page = ui.page
    body = _sec(ui, "triggers").locator('[data-aa-body="triggers"]')
    body.locator('[data-aa-trig-field="name"]').fill(name)
    if verifier != "agnes":
        body.locator('[data-aa-trig-field="verifier"]').select_option(verifier)
    if secret:
        body.locator('[data-aa-trig-field="secret"]').fill(secret)
    body.locator('[data-aa-trig-field="prompt"]').fill(prompt)
    for ev in events:
        chip = body.locator('[data-aa-chip-in="trig.events"]')
        chip.fill(ev)
        chip.press("Enter")
    body.locator("[data-aa-trig-create]").click()
    page.wait_for_selector(".aa-reveal", timeout=10_000)
    return body


def test_04_triggers(ui, world):
    page = ui.page
    slug = world["state"]["slug"]
    agent_id = world["state"]["agent_id"]
    sec = _expand(ui, "triggers")
    body = sec.locator('[data-aa-body="triggers"]')

    # -- invalid template → readable error.
    body.locator('[data-aa-trig-field="name"]').fill("bad-tpl")
    body.locator('[data-aa-trig-field="prompt"]').fill("Hello {{ payload.title ")
    ui.expect_http(422, "/triggers")
    ui.expect_http(400, "/triggers")
    body.locator("[data-aa-trig-create]").click()
    err = body.locator('[data-aa-err="triggers"]')
    err.wait_for(state="visible")
    assert "prompt template" in err.inner_text().lower(), err.inner_text()
    ui.expected_http.clear()
    body.locator('[data-aa-trig-field="name"]').fill("")

    # -- agnes trigger with a filter chip.
    body = _create_trigger_via_ui(
        ui,
        name="ticket-intake",
        verifier="agnes",
        prompt="Triage ticket {{ payload.title }} ({{ event }})",
        events=["ticket.created"],
    )
    reveal = body.locator(".aa-reveal")
    secret = reveal.locator("#aa-secret-val").input_value()
    fire_url = reveal.locator("#aa-reveal-url").input_value()
    assert len(secret) >= 16
    assert "/api/v1/triggers/" in fire_url and fire_url.endswith("/fire")
    assert "shown once" in reveal.inner_text()
    ui.shot("04a-trigger-secret-revealed", reveal)

    reveal.get_by_role("button", name="Copy secret").click()
    page.wait_for_timeout(300)
    copied = page.evaluate("navigator.clipboard.readText().catch(() => null)")
    if copied is not None:
        assert copied == secret
    reveal.get_by_role("button", name="Copy URL").click()
    page.wait_for_timeout(300)
    copied = page.evaluate("navigator.clipboard.readText().catch(() => null)")
    if copied is not None:
        assert copied == fire_url

    reveal.get_by_role("button", name="I have stored it").click()
    assert body.locator(".aa-reveal").count() == 0
    assert secret not in page.content()
    rows = _ok(_http("GET", f"/api/v1/agents/{slug}/triggers"))["data"]
    trig = next(r for r in rows if r["name"] == "ticket-intake")
    assert "secret" not in trig
    assert trig["event_filter"] == ["ticket.created"]
    trigger_id = trig["id"]
    world["state"].update(trigger_id=trigger_id, secret=secret)

    # -- reload: the secret is gone for good.
    _open_builder(ui, agent_id)
    sec = _expand(ui, "triggers")
    body = sec.locator('[data-aa-body="triggers"]')
    assert body.locator(".aa-reveal").count() == 0
    assert secret not in page.content()
    assert _summary(ui, "triggers") == "1 of 1 on"

    # -- fire: good signature (matches filter), bad signature, filtered-out event.
    good = _fire(trigger_id, secret, {"title": "Printer on fire"}, event="ticket.created", delivery="dlv-good-1")
    assert good[0] == 202 and good[1]["status"] == "accepted", good
    world["state"]["run_id"] = good[1]["run_id"]
    bad = _fire(trigger_id, secret, {"title": "x"}, event="ticket.created", delivery="dlv-bad-sig", good=False)
    assert bad[0] == 401, bad
    ignored = _fire(trigger_id, secret, {"title": "y"}, event="ticket.closed", delivery="dlv-ignored-1")
    assert ignored[0] == 202 and ignored[1]["status"] == "ignored", ignored

    row = body.locator(".ag-row", has_text="ticket-intake")
    row.locator("[data-aa-trig-deliv]").click()
    table = row.locator(".aa-table")
    table.wait_for(state="visible", timeout=10_000)
    text = table.inner_text()
    assert "accepted" in text and "ignored" in text, text
    assert "dlv-good-1" in text and "dlv-ignored-1" in text
    # A refused signature is never recorded (unauthenticated input).
    assert "dlv-bad-sig" not in text
    ui.shot("04b-trigger-deliveries", sec)
    row.locator("[data-aa-trig-deliv]").click()
    assert row.locator(".aa-table").count() == 0

    # -- disable / enable
    toggle = row.locator("[data-aa-trig-toggle]")
    toggle.click()
    page.wait_for_function(
        """() => document.querySelector('[data-aa-trig-toggle]').getAttribute('aria-pressed') === 'false'"""
    )
    assert _summary(ui, "triggers") == "0 of 1 on"
    off = _fire(trigger_id, secret, {"title": "z"}, event="ticket.created", delivery="dlv-while-off")
    assert off[0] == 404, off
    row.locator("[data-aa-trig-toggle]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-aa-trig-toggle]').getAttribute('aria-pressed') === 'true'"""
    )
    assert _summary(ui, "triggers") == "1 of 1 on"

    # -- rotate (cancel, then confirm) → new secret shown once; old stops verifying.
    row.locator("[data-aa-trig-rotate]").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    assert body.locator(".aa-reveal").count() == 0
    row.locator("[data-aa-trig-rotate]").click()
    ui.shot("04c-trigger-rotate-modal")
    _confirm_modal(page, "Rotate secret")
    body.locator(".aa-reveal").wait_for(state="visible")
    new_secret = body.locator("#aa-secret-val").input_value()
    assert new_secret and new_secret != secret
    old = _fire(trigger_id, secret, {"title": "old"}, event="ticket.created", delivery="dlv-old-secret")
    assert old[0] == 401, old
    body.get_by_role("button", name="I have stored it").click()
    world["state"]["secret"] = new_secret

    # -- a github-verifier trigger with a provided secret.
    body = _create_trigger_via_ui(
        ui,
        name="gh-prs",
        verifier="github",
        prompt="Review {{ payload.pull_request.html_url }}",
        events=["pull_request.opened"],
        secret=GITHUB_SECRET,
    )
    assert body.locator("#aa-secret-val").input_value() == GITHUB_SECRET
    body.get_by_role("button", name="I have stored it").click()
    assert _summary(ui, "triggers") == "2 of 2 on"
    kinds = body.locator(".ag-row .ag-kind").all_text_contents()
    assert sorted(kinds) == ["agnes", "github"], kinds
    ui.shot("04d-triggers-two", sec)

    # -- delete the github one (cancel first).
    gh_row = body.locator(".ag-row", has_text="gh-prs")
    gh_row.locator("[data-aa-trig-del]").click()
    page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
    assert _summary(ui, "triggers") == "2 of 2 on"
    gh_row.locator("[data-aa-trig-del]").click()
    _confirm_modal(page, "Delete trigger")
    page.wait_for_function(
        """() => document.querySelector('[data-sec="triggers"] .ag-sec-sum').textContent.trim() === '1 of 1 on'"""
    )
    names = [r["name"] for r in _ok(_http("GET", f"/api/v1/agents/{slug}/triggers"))["data"]]
    assert names == ["ticket-intake"], names
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 5. execution
# ---------------------------------------------------------------------------


def test_05_execution(ui, world):
    page = ui.page
    agent_id = world["state"]["agent_id"]
    sec = _expand(ui, "execution")
    body = sec.locator('[data-aa-body="execution"]')
    opts = body.locator('[data-aa-exec-field="template"] option').evaluate_all("os => os.map(o => o.value)")
    assert opts == ["", "coding"], opts
    hint = body.inner_text()
    assert "*.github.com" in hint and "pypi.org" in hint
    for ceiling in ("at most 50", "at most 600 seconds", "at most 5 USD"):
        assert ceiling in hint, (ceiling, hint)

    # Disallowed host → readable refusal.
    chip = body.locator('[data-aa-chip-in="exec.hosts"]')
    chip.fill("evil.example.com")
    chip.press("Enter")
    ui.expect_http(422, "/execution-profile")
    ui.expect_http(400, "/execution-profile")
    body.locator("[data-aa-exec-save]").click()
    err = body.locator('[data-aa-err="execution"]')
    err.wait_for(state="visible")
    msg = err.inner_text().strip()
    ui.shot("05a-execution-bad-host", sec)
    assert msg and "{" not in msg and "HTTP" not in msg, msg
    assert "evil.example.com" in msg or "allow" in msg.lower(), msg
    ui.expected_http.clear()
    body.locator('[data-aa-chip-rm="exec.hosts"]').first.click()

    # Above-ceiling number → readable refusal.
    body.locator('[data-aa-exec-field="maxTurns"]').fill("500")
    ui.expect_http(422, "/execution-profile")
    ui.expect_http(400, "/execution-profile")
    body.locator("[data-aa-exec-save]").click()
    page.wait_for_function(
        """() => { const e = document.querySelector('[data-aa-err="execution"]'); return e && !e.hidden && /50/.test(e.textContent); }"""
    )
    msg = body.locator('[data-aa-err="execution"]').inner_text().strip()
    assert "{" not in msg and "HTTP" not in msg, msg
    ui.expected_http.clear()
    ui.shot("05b-execution-above-ceiling", sec)

    # Local validation: non-number.
    body.locator('[data-aa-exec-field="maxTurns"]').fill("abc")
    body.locator("[data-aa-exec-save]").click()
    assert "whole number" in body.locator('[data-aa-err="execution"]').inner_text()

    # A valid profile.
    body.locator('[data-aa-exec-field="template"]').select_option("coding")
    chip = body.locator('[data-aa-chip-in="exec.hosts"]')
    chip.fill("api.github.com")
    chip.press("Enter")
    chip = body.locator('[data-aa-chip-in="exec.hosts"]')
    chip.fill("pypi.org")
    chip.press("Enter")
    body.locator('[data-aa-exec-field="maxTurns"]').fill("20")
    body.locator('[data-aa-exec-field="toolTimeout"]').fill("120")
    body.locator('[data-aa-exec-field="budget"]').fill("2.5")
    body.locator("[data-aa-exec-save]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-sec="execution"] .ag-sec-sum').textContent.trim() === 'Customized'"""
    )
    prof = _ok(_http("GET", f"/api/v1/agents/{agent_id}/execution-profile"))["profile"]
    assert prof["sandbox_template"] == "coding"
    assert sorted(prof["egress_allow"]) == ["api.github.com", "pypi.org"]
    assert prof["max_turns"] == 20 and prof["tool_timeout_s"] == 120
    assert float(prof["run_budget_usd"]) == 2.5
    ui.shot("05c-execution-saved", sec)

    # Survives a reload, then reset to defaults.
    _open_builder(ui, agent_id)
    sec = _expand(ui, "execution")
    body = sec.locator('[data-aa-body="execution"]')
    assert body.locator('[data-aa-exec-field="template"]').input_value() == "coding"
    assert body.locator('[data-aa-exec-field="maxTurns"]').input_value() == "20"
    body.locator("[data-aa-exec-clear]").click()
    page.wait_for_function(
        """() => document.querySelector('[data-sec="execution"] .ag-sec-sum').textContent.trim() === 'Defaults'"""
    )
    assert _ok(_http("GET", f"/api/v1/agents/{agent_id}/execution-profile"))["profile"] is None
    assert body.locator('[data-aa-exec-field="maxTurns"]').input_value() == ""
    assert body.locator("[data-aa-exec-clear]").count() == 0
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 6. runs
# ---------------------------------------------------------------------------


def test_06_runs(ui, world):
    page = ui.page
    st = world["state"]
    sec = _expand(ui, "runs")
    body = sec.locator('[data-aa-body="runs"]')
    body.locator("[data-aa-runs-refresh]").click()
    first = body.locator(".ag-rows .ag-row").first
    first.wait_for(state="visible", timeout=10_000)
    text = first.text_content()
    assert "webhook" in text, text
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", text), text
    status = first.locator(".ag-sch-status").first.inner_text().strip()
    assert status in {"queued", "running", "failed", "succeeded", "needs_input", "cancelled", "expired"}, status
    first.locator("[data-aa-run-detail]").click()
    detail = first.locator(".aa-detail")
    detail.wait_for(state="visible", timeout=10_000)
    assert "Outcome" in detail.inner_text()
    assert "Printer on fire" in detail.inner_text(), detail.inner_text()
    ui.shot("06a-runs-detail", sec)
    first.locator("[data-aa-run-detail]").click()
    assert first.locator(".aa-detail").count() == 0

    # >20 runs → "Show older runs" pages in the rest.
    for i in range(21):
        r = _fire(st["trigger_id"], st["secret"], {"title": f"bulk {i}"}, event="ticket.created", delivery=f"bulk-{i}")
        assert r[0] == 202 and r[1]["status"] == "accepted", r
    total = len(_ok(_http("GET", f"/api/v1/agents/{st['slug']}/runs?limit=100"))["data"])
    assert total >= 22, total
    body.locator("[data-aa-runs-refresh]").click()
    page.wait_for_function(
        """() => document.querySelectorAll('[data-aa-body="runs"] .ag-rows .ag-row').length === 20"""
    )
    more = body.locator("[data-aa-runs-more]")
    more.wait_for(state="visible")
    assert _summary(ui, "runs").endswith("recent") or "need" in _summary(ui, "runs")
    ui.shot("06b-runs-page-one", sec)
    more.click()
    page.wait_for_function(
        f"""() => document.querySelectorAll('[data-aa-body="runs"] .ag-rows .ag-row').length === {total}"""
    )
    assert body.locator("[data-aa-runs-more]").count() == 0
    ids = body.locator("[data-aa-run-detail]").evaluate_all("bs => bs.map(b => b.getAttribute('data-aa-run-detail'))")
    assert len(ids) == len(set(ids)), "a run is listed twice across pages"
    _assert_clean(ui)


# ---------------------------------------------------------------------------
# 7. keyboard + narrow viewport
# ---------------------------------------------------------------------------


def test_07_keyboard_and_narrow(ui, world):
    page = ui.page
    _open_builder(ui, world["state"]["agent_id"])
    for key in ("triggers", "approvals", "credentials", "execution", "runs"):
        _expand(ui, key)

    # Headers are keyboard-operable (role=button + focusable).
    head = _sec(ui, "execution").locator('[data-ag-toggle-sec="execution"]')
    assert head.get_attribute("role") == "button"
    assert head.get_attribute("tabindex") in ("0",), head.get_attribute("tabindex")
    head.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("""() => document.querySelector('[data-sec="execution"]').classList.contains('collapsed')""")
    page.keyboard.press("Enter")
    page.wait_for_function(
        """() => !document.querySelector('[data-sec="execution"]').classList.contains('collapsed')"""
    )

    # Every control inside the new sections is reachable by Tab (no tabindex=-1)
    # and shows a visible focus indicator.
    info = page.evaluate(
        """() => {
          const out = {unreachable: [], nofocus: []};
          const secs = ['triggers','approvals','credentials','execution','runs'];
          for (const k of secs) {
            const root = document.querySelector('[data-aa-body="' + k + '"]');
            for (const el of root.querySelectorAll('button:not([disabled]), input, select, textarea, a[href]')) {
              if (el.tabIndex < 0) out.unreachable.push(k + ':' + el.outerHTML.slice(0, 80));
            }
          }
          return out;
        }"""
    )
    assert not info["unreachable"], info
    btn = _sec(ui, "triggers").locator("[data-aa-trig-rotate]").first
    btn.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    style = btn.evaluate(
        """b => { const s = getComputedStyle(b); return {o: s.outlineStyle, ow: s.outlineWidth, bs: s.boxShadow,
                   fv: b.matches(':focus-visible')}; }"""
    )
    assert style["fv"], style
    assert (style["o"] != "none" and style["ow"] != "0px") or style["bs"] != "none", style
    ui.shot("07a-focus-visible", _sec(ui, "triggers"))

    # 420px: nothing in the new sections overflows horizontally — with the
    # widest content open (deliveries table, a run's prompt).
    trig_row = _sec(ui, "triggers").locator(".ag-row", has_text="ticket-intake")
    trig_row.locator("[data-aa-trig-deliv]").click()
    trig_row.locator(".aa-table").wait_for(state="visible", timeout=10_000)
    run_row = _sec(ui, "runs").locator(".ag-rows .ag-row").first
    run_row.locator("[data-aa-run-detail]").click()
    run_row.locator(".aa-detail").wait_for(state="visible", timeout=10_000)
    page.set_viewport_size({"width": 420, "height": 900})
    page.wait_for_timeout(400)
    over = page.evaluate(
        """() => {
          const bad = [];
          const vw = document.documentElement.clientWidth;
          for (const k of ['triggers','approvals','credentials','execution','runs']) {
            const sec = document.querySelector('[data-sec="' + k + '"]');
            const sr = sec.getBoundingClientRect();
            if (sr.right > vw + 1) bad.push(k + ' section right=' + sr.right + ' vw=' + vw);
            for (const el of sec.querySelectorAll('*')) {
              const r = el.getBoundingClientRect();
              if (r.width && (r.right > sr.right + 1 || r.right > vw + 1)) {
                bad.push(k + ': ' + el.tagName + '.' + el.className + ' right=' + Math.round(r.right) + ' > ' + Math.round(sr.right));
              }
            }
          }
          return {bad: bad.slice(0, 20), docW: document.documentElement.scrollWidth, vw};
        }"""
    )
    for key in ("triggers", "credentials", "execution", "runs"):
        _sec(ui, key).scroll_into_view_if_needed()
        ui.shot(f"07b-narrow-{key}")
    page.set_viewport_size({"width": 1400, "height": 1000})
    # Only the sections under test: at 420px the app rail's footer (setup
    # chain + user menu) widens the document on its own, on every page.
    assert not over["bad"], over
    _assert_clean(ui)
