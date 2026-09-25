# Universal Setup Prompt — Follow-ups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the "person already has Claude Code" install path: `/home` notices on its own when `agnes onboard` has finished, a person without an agent gets a pre-step, every tool list on the web pages comes from one registry, an admin can preview the install-prompt override exactly as an agent fetches it from `/llms.txt`, and one default workspace folder (`~/<workspace_dir>`) exists everywhere.

**Architecture:** Five roadmap items from the spec (P1, P3, P4, P5, P10) plus one CLI cleanup, on top of the prototype already on this branch. The server gains one self-scoped read endpoint (`GET /api/me/onboarding-status`) that the not-onboarded `/home` polls with a light timer and that `agnes onboarded status` prints. `app/web/agent_registry.py` grows two fields and becomes the single source for the tool tabs on `/how-it-works#connect` and `/mcp-connect` (the per-tool guide bodies move into `_connect/<agent id>.html` partials). `resolve_llms_txt` splits into a pure renderer plus the DB lookup so the admin preview endpoint can render unsaved text through the same pipeline. Every `~/Desktop/<workspace_dir>` becomes `~/<workspace_dir>`, guarded by a test.

**Tech Stack:** FastAPI + Pydantic, Jinja2 (`.html` autoescaped, `.jinja` NOT autoescaped), vanilla JS, DuckDB/Postgres through `*_repo()` factories, pytest with the session-shared `seeded_app` fixture, Typer CLI.

**Spec:** `docs/superpowers/specs/2026-09-03-universal-setup-prompt-design.md` — §8 (roadmap rows P1, P3, P4, P5), §12 (P10, revision 3 permission decision), §13 (open questions; question 1 stays as decided: `agnes onboard` flips the flag).

## Global Constraints

- **Branch and worktrees.** Work is on `feat/universal-setup-prompt` (PR #2344). A builder worktree has no `.venv`: run every Python and pytest command through the main checkout's interpreter, `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/python` and `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest`, from the worktree directory.
- **Vendor-agnostic public repo.** No customer names, hostnames, project ids. Files, comments and commit messages in English. No AI attribution in commits.
- **CHANGELOG.** Never edit `CHANGELOG.md`. This PR's fragment is `changelog.d/universal-setup-prompt.md` (already in the branch); only Task 5 appends to it. Other tasks emit their bullet in their report.
- **Templates.** `_agent_setup.jinja` is NOT autoescaped: every interpolation there needs `| e`. `.html` partials are autoescaped. Design-system rules (`tests/test_design_system_contract.py`): `--ds-*` tokens only, no raw `#hex`, no `var(--primary)`, no bare `:root {`, no `.container:has(`; page CSS lives in `app/web/static/css/home.css` for `/home`. Copy the token names from the neighbouring `.agent-*` rules in `home.css` (grep `agent-tile` there) rather than inventing new ones.
- **The word "Desktop".** Only *folder paths* change (`~/Desktop/…`, `$HOME\Desktop\…`, `%USERPROFILE%\Desktop\…`, `/Users/yourname/Desktop/…`). The product names "Claude Desktop" and "Claude Code (Desktop app)" stay.
- **Quality hook.** A PostToolUse hook runs ruff format + mypy on every edited Python file. After each Python edit run `git diff --stat`; if a file shows hundreds of changed lines you did not intend (a wholesale reformat of a file that was not ruff-clean), `git checkout -- <file>` and re-apply your hunk with a small `python3 - <<'EOF'` script instead of the Edit tool.
- **Tests.** Never call `create_app()` in a function-scoped fixture; use `seeded_app` / `shared_app` (`tests/test_home_agent_picker.py` and `tests/test_setup_code.py` show the pattern). Per task run the named test files; before pushing the integrated branch run the fast lane: `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`, then `.venv/bin/python scripts/verify_syncmap.py`.
- **Guards that fire on a new `/api/me/*` GET route** (Task 1 only): `src/audit_posture.py` `READ_POSTURE` entry, `tests/test_documentation_api_triple_surface.py` `_EXEMPT` entry, a row in `docs/api-reference.md` §9 inventory, and `make update-openapi-snapshot`.
- **Interface between Task 1 and Task 3:** `GET /api/me/onboarding-status` → `200 {"onboarded": bool, "last_pull_at": "<ISO 8601>" | null}`; `401` without a session or PAT. Task 3's page JS depends on exactly this shape; Task 3's tests assert markup only, so the two tasks can be built in parallel.
- **Interface between Task 2 and Task 3:** `/how-it-works` accepts `?tool=<agent id>` and opens that connector tab when the id is registered (Task 2); `/home`'s connector link points at `/how-it-works?tool=<agent id>#connect` (Task 3). Registry ids are the contract: `claude-code`, `codex`, `cursor`, `gemini-cli`, `opencode`, `vscode-copilot`, `claude-desktop`, `claude-ai`, `chatgpt`, `other`.

---

### Task 1: `GET /api/me/onboarding-status`, `agnes onboarded status`, onboard/init cleanup

**Files:**
- Modify: `app/api/me.py` (add the model + route directly after `post_onboarded`, line 58)
- Modify: `src/audit_posture.py` (`READ_POSTURE`, next to `"GET /api/me/home-stats": "exempt:self"`, ~line 1173)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`, next to the `/api/me/setup-code` entry, ~line 988)
- Modify: `docs/api-reference.md` (§9 inventory, the `/api/me` list at ~line 4022: insert `- /api/me/onboarding-status` between `home-stats` and `onboarded`)
- Regenerate: `tests/snapshots/openapi.json` (`make update-openapi-snapshot`)
- Modify: `cli/commands/onboarded.py` (`status`, lines 70–105, and the module docstring lines 8–12)
- Modify: `cli/commands/onboard.py` (`_run_init`, the `token_file=` argument at line 424)
- Modify: `cli/commands/init.py:130` (docstring) and `cli/commands/init.py:527` (hint text)
- Modify: `src/_bundled_seed/install-prompt/template.md.tmpl:53`
- Test (new): `tests/test_api_me_onboarding_status.py`
- Test (modify): `tests/test_cli_onboarded.py`, `tests/test_cli_onboard.py`

**Interfaces:**
- Produces: `GET /api/me/onboarding-status` → `OnboardingStatusResponse{onboarded: bool, last_pull_at: str | None}`, any authenticated principal (`get_current_user`), no audit row.
- Produces: `agnes onboarded status` prints `onboarded: True|False` from that endpoint and never fetches `/home`.

- [ ] **Step 1: Write the failing endpoint tests**

Create `tests/test_api_me_onboarding_status.py`:

```python
"""GET /api/me/onboarding-status — the self-scoped read behind the live /home
switch and `agnes onboarded status`. A pure read: no audit row, no side effect
(POST /api/me/onboarded is the writer)."""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_is_rejected(seeded_app):
    r = seeded_app["client"].get("/api/me/onboarding-status")
    assert r.status_code == 401


def test_fresh_user_is_not_onboarded(seeded_app):
    r = seeded_app["client"].get("/api/me/onboarding-status", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200
    assert r.json() == {"onboarded": False, "last_pull_at": None}


def test_reflects_the_flag_after_the_cli_flips_it(seeded_app):
    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    assert client.post("/api/me/onboarded", json={"source": "agnes_init", "onboarded": True}, headers=hdr).status_code == 200
    assert client.get("/api/me/onboarding-status", headers=hdr).json()["onboarded"] is True
    # and back, so a wiped workspace can re-walk setup
    client.post("/api/me/onboarded", json={"source": "self_unmark", "onboarded": False}, headers=hdr)
    assert client.get("/api/me/onboarding-status", headers=hdr).json()["onboarded"] is False


def test_last_pull_is_iso_or_null(seeded_app):
    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    # GET /api/sync/manifest stamps users.last_pull_at as a side effect.
    client.get("/api/sync/manifest", headers=hdr)
    value = client.get("/api/me/onboarding-status", headers=hdr).json()["last_pull_at"]
    assert value is None or ("T" in value and value[:4].isdigit())


def test_read_writes_no_audit_row(seeded_app):
    from src.repositories import audit_repo

    client = seeded_app["client"]
    hdr = _auth(seeded_app["analyst_token"])
    before = len(audit_repo().list(user_id=seeded_app["analyst_id"], limit=500))
    client.get("/api/me/onboarding-status", headers=hdr)
    after = len(audit_repo().list(user_id=seeded_app["analyst_id"], limit=500))
    assert after == before
```

If `seeded_app` exposes the analyst id under another key or `audit_repo().list` has a different signature, read `tests/conftest.py` and `src/repositories/audit.py` and adapt the two calls — the assertion (no new row) stays.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_api_me_onboarding_status.py -q -p no:cacheprovider`
Expected: FAIL — 404 on every request (route does not exist).

- [ ] **Step 3: Add the model and route**

In `app/api/me.py`, directly after `post_onboarded` (after line 58):

```python
class OnboardingStatusResponse(BaseModel):
    onboarded: bool
    last_pull_at: str | None = None


@router.get("/onboarding-status", response_model=OnboardingStatusResponse)
async def get_onboarding_status(user: dict = Depends(get_current_user)):
    """Self-scoped onboarding state — the read half of ``POST /api/me/onboarded``.

    Two clients: the not-yet-onboarded ``/home`` page polls it so the page can
    switch to the installed view the moment ``agnes onboard`` flips the flag
    (no reload by the person), and ``agnes onboarded status`` prints it. A
    pure read: no audit row, no side effect. Any authenticated principal —
    the CLI calls it with a PAT.
    """
    urow = users_repo().get_by_id(user["id"])
    last_pull_at = urow.get("last_pull_at") if urow else None
    return {
        "onboarded": bool(urow.get("onboarded")) if urow else False,
        "last_pull_at": last_pull_at.isoformat() if last_pull_at else None,
    }
```

Also extend the module docstring's first paragraph with one sentence: "``GET /api/me/onboarding-status`` is the matching read."

- [ ] **Step 4: Register the route with the guards**

`src/audit_posture.py`, in `READ_POSTURE` beside `"GET /api/me/home-stats": "exempt:self",`:

```python
    "GET /api/me/onboarding-status": "exempt:self",
```

`tests/test_documentation_api_triple_surface.py`, in `_EXEMPT` beside the `/api/me/setup-code` entry:

```python
    "/api/me/onboarding-status": (
        "self-scoped read of users.onboarded polled by the not-yet-onboarded /home "
        "page and printed by `agnes onboarded status` (the CLI surface). An MCP "
        "agent runs inside an installed workspace, so it is past onboarding by "
        "construction — a tool for it would answer a question it cannot ask"
    ),
```

`docs/api-reference.md` §9 `/api/me` list: add `- /api/me/onboarding-status` in alphabetical position (after `home-stats`, before `onboarded`).

Then: `make update-openapi-snapshot`.

- [ ] **Step 5: Run the endpoint tests and the guards**

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_api_me_onboarding_status.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py tests/test_route_auth_guard.py -q -p no:cacheprovider -n 4`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/api/me.py src/audit_posture.py tests/test_documentation_api_triple_surface.py docs/api-reference.md tests/snapshots/openapi.json tests/test_api_me_onboarding_status.py
git commit -m "feat(api): GET /api/me/onboarding-status — the read half of the onboarded flag"
```

- [ ] **Step 7: Write the failing CLI test for `agnes onboarded status`**

Append to `tests/test_cli_onboarded.py` (same `cli` fixture):

```python
def test_status_reads_the_json_endpoint_not_the_home_page(cli, monkeypatch):
    """`status` must be a pure read of GET /api/me/onboarding-status — never
    scraping /home for a CSS class, which broke every time the template moved."""
    runner, app = cli
    import cli.commands.onboarded as mod

    seen: list[str] = []
    real_get = mod.api_get

    def _spy(path, **kw):
        seen.append(path)
        return real_get(path, **kw)

    monkeypatch.setattr(mod, "api_get", _spy)
    r = runner.invoke(app, ["status"])
    assert r.exit_code == 0, r.output
    assert "onboarded: False" in r.output
    assert seen == ["/api/me/onboarding-status"]


def test_status_after_on_is_true(cli):
    runner, app = cli
    assert runner.invoke(app, ["on"]).exit_code == 0
    r = runner.invoke(app, ["status"])
    assert r.exit_code == 0, r.output
    assert "onboarded: True" in r.output
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_cli_onboarded.py -q -p no:cacheprovider`
Expected: the new spy test FAILS (`seen` contains `/api/me/profile` and `/home`).

- [ ] **Step 8: Rewrite `status`**

Replace the whole `status` command in `cli/commands/onboarded.py` (lines 70–105) with:

```python
@onboarded_app.command("status")
def status():
    """Print the calling user's current onboarded flag.

    A pure read of ``GET /api/me/onboarding-status`` — no audit row is
    written (``POST /api/me/onboarded`` is the writer).
    """
    resp = api_get("/api/me/onboarding-status")
    if resp.status_code != 200:
        typer.echo(f"could not determine status (status: {resp.status_code})", err=True)
        raise typer.Exit(2)
    typer.echo(f"onboarded: {bool(resp.json().get('onboarded'))}")
```

Replace the module docstring's last paragraph (lines 8–12, from "`status` is a thin GET wrapper" to the end of the docstring) with:

```
`status` reads `GET /api/me/onboarding-status`, the endpoint's read half.
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_cli_onboarded.py -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 9: Write the failing test for the token-file hand-off in `agnes onboard`**

Append to `tests/test_cli_onboard.py` (module already imports `onb`, `Path`, `inspect`):

```python
def test_run_init_passes_the_bootstrap_token_file_only_when_it_exists(monkeypatch, tmp_path):
    """After a setup-code (or saved-credential) sign-in the legacy bootstrap
    file ~/.agnes/token does not exist; handing its path to `agnes init`
    anyway made init print "--token-file … does not exist … re-run the 'Get
    your token' step on /home" — advice from the guide this flow replaced."""
    captured: dict = {}
    monkeypatch.setattr("cli.commands.init.init", lambda **kw: captured.update(kw))

    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: tmp_path / "absent")
    onb._run_init(workspace=tmp_path, server_url="https://agnes.example.com")
    assert captured["token_file"] is None

    present = tmp_path / "token"
    present.write_text("pat\n", encoding="utf-8")
    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: present)
    onb._run_init(workspace=tmp_path, server_url="https://agnes.example.com")
    assert captured["token_file"] == str(present)
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_cli_onboard.py -q -p no:cacheprovider -k bootstrap_token_file_only`
Expected: FAIL (`captured["token_file"]` is the absent path's string).

- [ ] **Step 10: Pass the path only when the file exists**

In `cli/commands/onboard.py::_run_init`, replace the `token_file=str(_bootstrap_token_path()),` argument (line 424) and its comment with:

```python
        # Path only — the token never reaches argv or this process's memory.
        # Handed over only when the legacy bootstrap file is actually there:
        # after a setup-code or saved-credential sign-in it is not, and naming
        # a missing file made `init` print the old guide's "Get your token"
        # recovery advice into a flow that has no such step.
        token_file=(str(_bootstrap_token_path()) if _bootstrap_token_path().is_file() else None),
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_cli_onboard.py -q -p no:cacheprovider`
Expected: PASS (including `test_run_init_passes_every_init_parameter`, which pins the keyword *set*, unchanged).

- [ ] **Step 11: One default folder in the CLI texts**

`cli/commands/init.py:130`: change `` ``~/Desktop/<brand>`` `` to `` ``~/<brand>`` ``.
`cli/commands/init.py:527`: change `"(e.g. ~/Desktop/Agnes), cd into it, and re-run "` to `"(e.g. ~/Agnes), cd into it, and re-run "`.
`src/_bundled_seed/install-prompt/template.md.tmpl:53`: change `(the install guide suggested a workspace folder such as ~/Desktop/Agnes).` to `(the install guide suggested a workspace folder such as ~/Agnes).`

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_cli_init.py tests/test_prompts_divergence.py tests/test_web_ui.py -q -p no:cacheprovider -n 4`
Expected: PASS. (If a test pins the literal `~/Desktop/Agnes` in one of these strings, update the expectation to `~/Agnes` — the test is documenting the default, not the folder name.)

- [ ] **Step 12: Commit**

```bash
git add cli/commands/onboarded.py cli/commands/onboard.py cli/commands/init.py src/_bundled_seed/install-prompt/template.md.tmpl tests/test_cli_onboarded.py tests/test_cli_onboard.py
git commit -m "fix(cli): onboarded status reads the JSON endpoint; onboard hands init the bootstrap file only when it exists; one default folder in CLI hints"
```

**Report bullet (Changed):** `agnes onboarded status` reads `GET /api/me/onboarding-status` instead of scraping `/home`; `agnes onboard` no longer prints the legacy "--token-file … does not exist … 'Get your token' step" note after a setup-code sign-in; CLI hints name `~/Agnes`, not `~/Desktop/Agnes`.

---

### Task 2: One registry for the tool tabs on `/how-it-works#connect` and `/mcp-connect`

**Files:**
- Modify: `app/web/agent_registry.py` (dataclass lines 33–39, `AGENTS` lines 42–116, helpers after line 123)
- Modify: `app/web/templates/how_it_works.html` (tab strip lines 843–851; the six panels lines 853–1086; tab JS at lines 1866–1884; the CLI tutorial folder lines 1200–1221)
- Create: `app/web/templates/_connect/claude-code.html`, `_connect/claude-desktop.html`, `_connect/claude-ai.html`, `_connect/cursor.html`, `_connect/vscode-copilot.html`, `_connect/chatgpt.html`
- Modify: `app/web/templates/mcp_connect.html` (tab strip lines 119–129; VS Code panel ids lines 141–148; JS `_buildSnippets` line ~200 and the `snippet-vscode` id it writes)
- Modify: `app/web/router.py` (`how_it_works` route ~line 1460 `ctx = _build_context(...)`; `mcp_connect` route ~line 1534)
- Test (new): `tests/test_agent_registry_single_source.py`
- Test (modify): `tests/test_web_how_it_works.py` (lines 99–112), `tests/test_mcp_connect.py`

**Interfaces:**
- Produces: `Agent.connect_guide: str | None` (template partial path, e.g. `"_connect/claude-code.html"`), `Agent.token_snippet: bool`; `connect_agents() -> list[Agent]`; `token_snippet_agents() -> list[Agent]`.
- Produces: `/how-it-works` honours `?tool=<agent id>` (opens that connector tab, remembers it).
- Renames: connector tab ids `claude-web` → `claude-ai`, `vscode` → `vscode-copilot` (registry ids win). A stale `agnes.hiw.tool` localStorage value simply falls back to the first tab.

- [ ] **Step 1: Write the failing registry + single-source tests**

Create `tests/test_agent_registry_single_source.py`:

```python
"""One registry (app/web/agent_registry.py) drives every tool list on the web
pages — the picker on /home, the connector tabs on /how-it-works#connect and
the snippet tabs on /mcp-connect. These tests fail when a page grows its own
hardcoded tool list again (the drift the registry replaced), or when the
registry and the `_connect/` partials disagree."""

from __future__ import annotations

import re
from pathlib import Path

from app.web.agent_registry import AGENTS, connect_agents, token_snippet_agents

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


def test_connect_guides_cover_the_six_tools_in_registry_order():
    assert [a.id for a in connect_agents()] == [
        "claude-code",
        "cursor",
        "vscode-copilot",
        "claude-desktop",
        "claude-ai",
        "chatgpt",
    ]


def test_token_snippets_exist_for_the_three_editor_clients():
    assert [a.id for a in token_snippet_agents()] == ["claude-code", "cursor", "vscode-copilot"]


def test_every_connect_agent_has_its_partial():
    for agent in connect_agents():
        assert agent.connect_guide == f"_connect/{agent.id}.html"
        assert (TEMPLATES / agent.connect_guide).is_file(), agent.connect_guide


def test_every_connect_partial_belongs_to_a_registered_agent():
    ids = {a.id for a in AGENTS}
    for path in (TEMPLATES / "_connect").glob("*.html"):
        assert path.stem in ids, f"{path.name} has no registry entry — add the Agent or delete the partial"


def test_how_it_works_has_no_hardcoded_tool_tabs():
    src = (TEMPLATES / "how_it_works.html").read_text(encoding="utf-8")
    literal = re.findall(r'class="aic-tab[^"]*"[^>]*data-tab="([a-z][a-z0-9-]*)"', src)
    assert literal == [], f"tool tabs come from the registry loop; literal ids found: {literal}"
    assert 'data-tab="{{ agent.id }}"' in src
    assert "{% include agent.connect_guide %}" in src


def test_mcp_connect_has_no_hardcoded_tool_tabs():
    src = (TEMPLATES / "mcp_connect.html").read_text(encoding="utf-8")
    literal = re.findall(r'class="mcp-tab-btn[^"]*"[^>]*data-tab="([a-z][a-z0-9-]*)"', src)
    assert literal == [], f"snippet tabs come from the registry loop; literal ids found: {literal}"
    for agent in token_snippet_agents():
        assert f'id="tab-{agent.id}"' in src, agent.id
        assert f'id="snippet-{agent.id}"' in src, agent.id


def test_how_it_works_renders_a_tab_and_panel_per_connect_agent(seeded_app):
    body = seeded_app["client"].get(
        "/how-it-works", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    ).text
    for agent in connect_agents():
        assert f'data-tab="{agent.id}"' in body, agent.id
        assert f'data-panel="{agent.id}"' in body, agent.id
    assert 'data-tab="claude-web"' not in body
    assert 'data-tab="vscode"' not in body


def test_how_it_works_honours_the_tool_query_parameter(seeded_app):
    body = seeded_app["client"].get(
        "/how-it-works", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    ).text
    assert "URLSearchParams(window.location.search).get('tool')" in body
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_agent_registry_single_source.py -q -p no:cacheprovider`
Expected: FAIL with `ImportError: cannot import name 'connect_agents'`.

- [ ] **Step 2: Extend the registry**

In `app/web/agent_registry.py`:

Add below `_STATIC_TOOLS_DIR` (line 24):

```python
_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def _guide_if_exists(agent_id: str) -> str | None:
    """Template partial holding the tool's MCP-connector steps — rendered as
    that tool's tab on /how-it-works#connect. None when the tool has no guide
    yet, so the tab strip never links an empty panel."""
    rel = f"_connect/{agent_id}.html"
    return rel if (_TEMPLATES_DIR / rel).is_file() else None
```

Replace the dataclass (lines 33–39) with:

```python
@dataclass(frozen=True)
class Agent:
    id: str
    label: str
    capability: Literal["commands", "connector"]
    hint: str
    icon: str | None
    # /how-it-works#connect: partial with this tool's connector steps, or None.
    connect_guide: str | None = None
    # /mcp-connect: the page can write a token-bearing config snippet for it.
    token_snippet: bool = False
```

In `AGENTS`, add the two keyword arguments to these six entries (leave the other four untouched):

```python
    Agent("claude-code", "Claude Code", "commands", "Restart Claude Code after the install so hooks and plugins load.", _icon_if_exists("claude-code.ico"),
          connect_guide=_guide_if_exists("claude-code"), token_snippet=True),
    Agent("cursor", "Cursor", "commands", "Use Cursor's agent chat; it can run the install commands.", _icon_if_exists("cursor.ico"),
          connect_guide=_guide_if_exists("cursor"), token_snippet=True),
    Agent("vscode-copilot", "VS Code (Copilot)", "commands", "Use Copilot agent mode so it can run commands.", _icon_if_exists("vscode.ico"),
          connect_guide=_guide_if_exists("vscode-copilot"), token_snippet=True),
    Agent("claude-desktop", "Claude Desktop", "connector", "Claude Desktop can't run a terminal — connect it with the connector URL instead.", _icon_if_exists("claude-desktop.ico"),
          connect_guide=_guide_if_exists("claude-desktop")),
    Agent("claude-ai", "Claude.ai", "connector", "Claude.ai can't run a terminal — connect it with the connector URL instead.", None,
          connect_guide=_guide_if_exists("claude-ai")),
    Agent("chatgpt", "ChatGPT", "connector", "ChatGPT can't run a terminal — connect it with the connector URL instead.", _icon_if_exists("chatgpt.ico"),
          connect_guide=_guide_if_exists("chatgpt")),
```

(Keep the existing multi-line formatting of the file; only the two new arguments are new. The registry order is unchanged.)

Add after `get_agent` (line 123):

```python
def connect_agents() -> list[Agent]:
    """Agents with a connector guide — the tab strip on /how-it-works#connect,
    in registry (display) order."""
    return [agent for agent in AGENTS if agent.connect_guide]


def token_snippet_agents() -> list[Agent]:
    """Agents /mcp-connect can write a token-bearing config snippet for."""
    return [agent for agent in AGENTS if agent.token_snippet]
```

Update the module docstring (lines 1–13): it currently says the registry is only the /home panel's — add one sentence: "It also drives the connector tab strip on /how-it-works#connect (`connect_agents()`) and the snippet tabs on /mcp-connect (`token_snippet_agents()`); see tests/test_agent_registry_single_source.py."

- [ ] **Step 3: Move the six panel bodies into partials**

`how_it_works.html` line 5 imports the icon macros: `{% import "macros/_icon.html" as ico %}`. An `{% include %}` receives the caller's context, and template-level imports are part of it, so the partials can call `ico.icon(...)` as they do today — but verify in Step 6 by rendering; if `ico` is undefined inside a partial, add `{% import "macros/_icon.html" as ico %}` as the first line of each partial.

For each of the six panels, cut the content BETWEEN the wrapper's opening tag and its closing `</div>` and paste it into the partial named by the panel's new id:

| current wrapper (line) | partial |
|---|---|
| `<div class="aic-panel is-active" data-panel="claude-code" role="tabpanel">` (853) | `_connect/claude-code.html` |
| `<div class="aic-panel" data-panel="claude-desktop" role="tabpanel">` (892) | `_connect/claude-desktop.html` |
| `<div class="aic-panel" data-panel="claude-web" role="tabpanel">` (929) | `_connect/claude-ai.html` |
| `<div class="aic-panel" data-panel="cursor" role="tabpanel">` (964) | `_connect/cursor.html` |
| `<div class="aic-panel" data-panel="vscode" role="tabpanel">` (1005) | `_connect/vscode-copilot.html` |
| `<div class="aic-panel" data-panel="chatgpt" role="tabpanel">` (1053) | `_connect/chatgpt.html` |

Each partial starts with a two-line comment, for example:

```jinja
{# /how-it-works#connect — Claude Code connector steps. Rendered inside the
   registry-driven tab loop (app/web/agent_registry.py: connect_guide). #}
```

Then replace the tab strip (lines 843–851) AND the six wrapper blocks with:

```jinja
      <div class="aic-tabs" role="tablist" aria-label="Choose your AI tool">
        {% for agent in connect_agents %}
        <button type="button" class="aic-tab{% if loop.first %} is-active{% endif %}" role="tab"
                aria-selected="{{ 'true' if loop.first else 'false' }}" data-tab="{{ agent.id }}">{% if agent.icon %}<img src="{{ static_url(agent.icon) }}" alt="" width="18" height="18"> {% endif %}{{ agent.label }}</button>
        {% endfor %}
      </div>

      {# One panel per registered connector guide — the body lives in
         _connect/<agent id>.html so a new tool is one registry entry plus
         one partial, never a second hand-written list. #}
      {% for agent in connect_agents %}
      <div class="aic-panel{% if loop.first %} is-active{% endif %}" data-panel="{{ agent.id }}" role="tabpanel">
        {% include agent.connect_guide %}
      </div>
      {% endfor %}
```

The `aic-token-fallback` paragraph and everything after the last panel stay where they are.

- [ ] **Step 4: `?tool=` support and the folder default in the CLI tutorial**

In `how_it_works.html` replace the initial restore (the comment block + `showTool(recall('tool'));` at ~lines 1881–1884) with:

```js
  // Open the tool the reader asked for (`?tool=<id>`, e.g. from /home's
  // connector card), else last visit's, else the markup default. A removed
  // or unknown id must not leave every panel hidden.
  var requestedTool = null;
  try { requestedTool = new URLSearchParams(window.location.search).get('tool'); } catch (e) { /* no URL API */ }
  if (requestedTool && showTool(requestedTool)) {
    remember('tool', requestedTool);
  } else {
    showTool(recall('tool'));
  }
```

In the CLI tutorial (lines 1200–1221) change every folder path: `~/Desktop/{{ workspace_dir }}` → `~/{{ workspace_dir }}` (four places: the callout, `#tut-mkdir-unix`, `#tut-cd-unix`, and the callout in step 3 if present) and `$HOME\Desktop\{{ workspace_dir }}` → `$HOME\{{ workspace_dir }}` (`#tut-mkdir-win` twice, `#tut-cd-win` once). Rewrite the tip callout text at line 1200 to:

```
<strong>Tip: keep it in your home folder.</strong> <span class="aic-code">~/{{ workspace_dir }}</span> on macOS and Linux, <span class="aic-code">%USERPROFILE%\{{ workspace_dir }}</span> on Windows — the same folder the setup prompt on /home uses. Desktop and Documents are often cloud-synced, and the workspace holds company data.
```

(Keep whatever trailing markup the original callout had after the path.)

- [ ] **Step 5: `/mcp-connect` tab strip from the registry**

In `mcp_connect.html` replace lines 119–129 (the `.mcp-client-tabs` div) with:

```jinja
      <div class="mcp-client-tabs" role="tablist" aria-label="Editor">
        {% for agent in token_snippet_agents %}
        <button class="mcp-tab-btn{% if loop.first %} is-active{% endif %}" role="tab"
                aria-selected="{{ 'true' if loop.first else 'false' }}" aria-controls="tab-{{ agent.id }}" id="tbtn-{{ agent.id }}"
                data-tab="{{ agent.id }}">{{ agent.label }}</button>
        {% endfor %}
      </div>
```

The three panels keep their hand-written bodies but their ids follow the registry: rename `id="tab-vscode"` → `id="tab-vscode-copilot"`, `aria-labelledby="tbtn-vscode"` → `aria-labelledby="tbtn-vscode-copilot"`, `id="snippet-vscode"` → `id="snippet-vscode-copilot"`, `data-copy-target="snippet-vscode"` → `data-copy-target="snippet-vscode-copilot"`; in the JS `_buildSnippets`, the line that writes the VS Code snippet (`document.getElementById('snippet-vscode')`) → `'snippet-vscode-copilot'`. Reorder the three panels to registry order (claude-code, cursor, vscode-copilot) and move `is-active` from the Cursor panel to the Claude Code panel so the first tab and the first panel agree.

- [ ] **Step 6: Pass the lists from the routes**

`app/web/router.py`, `how_it_works` route: add `connect_agents=connect_agents(),` to the `_build_context(...)` call (~line 1461) with `from app.web.agent_registry import connect_agents` inside the function (the file already imports `AGENTS, build_example_prompts` lazily inside the `/home` route at ~line 1371 — follow that style). `mcp_connect` route (~line 1534): add `token_snippet_agents=token_snippet_agents(),` the same way.

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_agent_registry_single_source.py tests/test_web_how_it_works.py tests/test_mcp_connect.py tests/test_mcp_connector_ui_switch.py tests/test_home_agent_picker.py tests/test_brand_prose_sweep.py tests/test_design_system_contract.py -q -p no:cacheprovider -n 4`
Expected: everything passes except `tests/test_web_how_it_works.py::test_all_six_tool_tabs_migrated[claude-web]` and `[vscode]` (old ids) and possibly `tests/test_mcp_connect.py` if it pins `tab-vscode`.

- [ ] **Step 7: Update the pinned ids**

In `tests/test_web_how_it_works.py` lines 99–112 replace the parametrize list with the registry:

```python
from app.web.agent_registry import connect_agents


@pytest.mark.parametrize("tool", [a.id for a in connect_agents()])
def test_all_six_tool_tabs_migrated(page, tool):
    """Every registered connector guide survives as a tab + panel (six today).

    Six was a deliberate call over "top two + More tools": measured against
    the real `.aic-tab` metrics the strip needs ~640px inside an 860px column,
    so every tool stays one click away with no overflow. The ids are the
    registry's — `claude-ai` and `vscode-copilot`, not the retired
    `claude-web` / `vscode`.
    """
    assert f'data-panel="{tool}"' in page
    assert f'data-tab="{tool}"' in page
```

Grep `tests/` for `claude-web` and `"vscode"` tab literals (`grep -rn 'claude-web\|tab-vscode"\|data-tab="vscode"' tests/`) and update any other pin the same way.

Run the Step 6 command again. Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add app/web/agent_registry.py app/web/templates/how_it_works.html app/web/templates/_connect app/web/templates/mcp_connect.html app/web/router.py tests/test_agent_registry_single_source.py tests/test_web_how_it_works.py tests/test_mcp_connect.py
git commit -m "refactor(web): one agent registry drives the tool tabs on /how-it-works and /mcp-connect"
```

**Report bullet (Changed):** The tool tabs on `/how-it-works#connect` and `/mcp-connect` are rendered from the same registry as the `/home` agent picker (`app/web/agent_registry.py`); per-tool connector steps live in `_connect/<agent id>.html`. Tab ids follow the registry: `claude-ai` and `vscode-copilot` replace `claude-web` and `vscode`. `/how-it-works?tool=<id>` opens that tool's tab. The CLI tutorial on `/how-it-works` recommends `~/<workspace_dir>`.

---

### Task 3: `/home` — live completion, "Don't have an agent yet?" pre-step, one default folder

**Files:**
- Modify: `app/web/templates/_agent_setup.jinja` (card attributes lines 48–51; insert the pre-step before `.agent-tile-grid` line 52; waiting text lines 120–124; JS: `selectAgent` lines 176–194, tile wiring 196–200, new blocks before the closing `})();`)
- Create: `app/web/templates/_install_claude_code.html`
- Modify: `app/web/templates/home_not_onboarded.html` (step 1 lines 115–165; every folder path listed below; the finish-strip and callout texts lines 419–423 and 445–449)
- Modify: `app/web/templates/setup_advanced.html` (folder paths at lines 296, 312, 340, 344, 346, 367, 371, 381, 385, 529, 553, 555, 558)
- Modify: `app/web/static/css/home.css` (append `.agent-prestep*` and `.agent-link-button` rules)
- Test (modify): `tests/test_home_agent_picker.py`; check `tests/test_web_home_page.py` and `tests/test_setup_advanced_page.py` for `Desktop` pins

**Interfaces:**
- Consumes: `GET /api/me/onboarding-status` → `{"onboarded": bool, ...}` (Task 1); `/how-it-works?tool=<id>#connect` (Task 2).
- Produces: `#agent-setup[data-onboarded="true|false"]`; `details#agentPrestep`; partial `_install_claude_code.html` parameterised by `cc_id_prefix`.

- [ ] **Step 1: Write the failing page tests**

Append to `tests/test_home_agent_picker.py` (reuse its `_home(seeded_app, token)` helper):

```python
# ── Live completion, pre-step, one default folder ─────────────────────────


def test_home_not_onboarded_polls_onboarding_status(seeded_app):
    """The not-onboarded page carries the poller that switches the view when
    `agnes onboard` flips the flag — no reload by the person."""
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert 'data-onboarded="false"' in body
    assert "/api/me/onboarding-status" in body
    assert "installed=1" in body
    assert "This page switches to the installed view on its own" in body


def test_home_onboarded_card_is_marked_onboarded(seeded_app):
    body = _home(seeded_app, seeded_app["onboarded_analyst_token"]).text
    assert 'data-onboarded="true"' in body


def test_home_prestep_offers_install_and_connector_routes(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert_element(body, "details", attrs={"id": "agentPrestep"})
    assert "Don't have an AI agent yet?" in body
    # the shared Claude Code installer partial, with the pre-step's id prefix
    assert 'id="prestep-cmd-claude-unix"' in body
    assert "curl -fsSL https://claude.ai/install.sh | bash" in body
    # the no-install route selects a connector tile
    for agent_id in ("claude-desktop", "claude-ai", "chatgpt"):
        assert f'data-select-agent="{agent_id}"' in body


def test_home_manual_guide_reuses_the_installer_partial(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert 'id="install-cmd-claude-unix"' in body  # legacy step 1, same partial, default prefix
    assert body.count("https://claude.ai/install.sh | bash") == 2  # pre-step + step 1, nothing else


def test_home_has_one_default_folder(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert "~/Desktop/" not in body
    assert "\\Desktop\\" not in body
    assert "/Users/yourname/Desktop" not in body
```

If the fixture has no onboarded-analyst token, look at how `test_home_onboarded_gets_agent_setup_collapsed_not_primary` obtains an onboarded user in this file and use the same helper.

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_home_agent_picker.py -q -p no:cacheprovider`
Expected: the five new tests FAIL.

- [ ] **Step 2: Create the shared installer partial**

Create `app/web/templates/_install_claude_code.html`:

```jinja
{# Install Claude Code — the official installer, one command per OS.

   Shared by the "Don't have an AI agent yet?" pre-step of the agent picker
   and by step 1 of the legacy manual guide on the same page, so the two never
   drift. Set `cc_id_prefix` before including: the copy buttons target ids
   and the partial appears twice on the not-onboarded /home. The default
   prefix reproduces the legacy ids (`install-cmd-claude-unix`). The page-wide
   `.os-tab` and `.copy-btn` handlers in home_not_onboarded.html wire both
   copies. #}
{% set cc_id_prefix = cc_id_prefix if cc_id_prefix is defined and cc_id_prefix else 'install' %}
<div class="os-tabs" role="tablist" aria-label="Operating system">
    <button type="button" role="tab" class="os-tab is-active"
            data-os-tab="unix" aria-selected="true">macOS / Linux</button>
    <button type="button" role="tab" class="os-tab"
            data-os-tab="windows" aria-selected="false">Windows (PowerShell)</button>
</div>
<div class="install-cmd" role="tabpanel" data-os-panel="unix">
    <span class="multiline" id="{{ cc_id_prefix }}-cmd-claude-unix">curl -fsSL https://claude.ai/install.sh | bash</span>
    <button class="copy-btn" data-copy-target="{{ cc_id_prefix }}-cmd-claude-unix">Copy</button>
</div>
<div class="install-cmd" role="tabpanel" data-os-panel="windows" hidden>
    <span class="multiline" id="{{ cc_id_prefix }}-cmd-claude-windows">irm https://claude.ai/install.ps1 | iex</span>
    <button class="copy-btn" data-copy-target="{{ cc_id_prefix }}-cmd-claude-windows">Copy</button>
</div>
<p class="step-lede" style="margin-top: 14px;">
    Once it finishes, verify with <code>claude --version</code>, then sign in with
    <code>claude</code> (one-time OAuth in your browser) &mdash; type <code>/exit</code>
    when you're signed in to come back to the terminal.
    See <em>command not found</em>? Close and reopen the terminal, then try again &mdash;
    the installer can't refresh an already-open window.
    Don't have a Claude license yet?
    <a href="/setup-advanced#claude-plan">Here's how to get one</a>
    (Pro&nbsp;/&nbsp;Max&nbsp;5×&nbsp;/&nbsp;Max&nbsp;20×&nbsp;/&nbsp;Enterprise &mdash; Enterprise is the option for Finance and Legal).
</p>
```

In `home_not_onboarded.html` step 1 (lines 115–165): keep the `step-num`, the `label`, the first `step-lede` ("Claude Code is the CLI tool…") and the "Don't have a terminal open yet?" callout; replace the OS tabs, the two `install-cmd` blocks, the long Jinja comment and the closing `step-lede` paragraph with:

```jinja
            {% set cc_id_prefix = 'install' %}
            {% include "_install_claude_code.html" %}
```

Move the "Don't have a terminal open yet?" callout so it sits right after the include (order: lede → include → callout).

- [ ] **Step 3: The pre-step, the onboarded flag and the poller in `_agent_setup.jinja`**

Add to the card's opening tag (lines 48–51) the attribute:

```jinja
     data-onboarded="{{ 'true' if onboarded else 'false' }}"
```

Insert before `<div class="agent-tile-grid" …>` (line 52):

```jinja
    <details class="agent-prestep" id="agentPrestep">
        <summary class="agent-prestep-summary">Don't have an AI agent yet?</summary>
        <div class="agent-prestep-body">
            <div class="agent-prestep-option">
                <p class="agent-prestep-lede"><strong>Install Claude Code</strong> &mdash; a terminal tool, about three minutes.
                    Run the command below, then come back here, keep <em>Claude Code</em> selected and paste the prompt.</p>
                {% set cc_id_prefix = 'prestep' %}
                {% include "_install_claude_code.html" %}
            </div>
            <div class="agent-prestep-option">
                <p class="agent-prestep-lede"><strong>Nothing to install</strong> &mdash; use
                    <button type="button" class="agent-link-button" data-select-agent="claude-desktop">Claude Desktop</button>,
                    <button type="button" class="agent-link-button" data-select-agent="claude-ai">Claude.ai</button> or
                    <button type="button" class="agent-link-button" data-select-agent="chatgpt">ChatGPT</button>
                    with the connector URL. Picking one selects it below.</p>
            </div>
        </div>
    </details>
```

(The partial is `.html`, so it is autoescaped even though this file is not; the literal text above contains no interpolation.)

Replace the waiting paragraph (lines 121–123) with:

```jinja
        <p class="agent-tryitout-waiting" id="agentTryItOutWaiting">
            Waiting for your agent &mdash; paste the prompt above and send it.
            This page switches to the installed view on its own when <code>agnes onboard</code> finishes.
        </p>
```

In `selectAgent(...)`, after the `connectorLabelEl` line, add:

```js
        if (connectorLinkEl) {
            connectorLinkEl.setAttribute('href', '/how-it-works?tool=' + encodeURIComponent(id) + '#connect');
        }
```

and declare `var connectorLinkEl = document.getElementById('agentConnectorLink');` next to the existing `connectorLabelEl` lookup.

After the tile click wiring (line 200), add:

```js
    // Pre-step "Nothing to install": the inline tool names select the tile.
    Array.prototype.slice.call(card.querySelectorAll('[data-select-agent]')).forEach(function (btn) {
        btn.addEventListener('click', function () {
            selectAgent(btn.getAttribute('data-select-agent'));
            var grid = card.querySelector('.agent-tile-grid');
            if (grid && grid.scrollIntoView) { grid.scrollIntoView({ block: 'nearest' }); }
        });
    });
```

Before the final `})();`, add:

```js
    // ── Live completion ─────────────────────────────────────────────────
    // While the guide is showing, ask the server every few seconds whether
    // `agnes onboard` has flipped users.onboarded (it POSTs /api/me/onboarded
    // on a clean run); switch to the installed view without a reload by the
    // person. Paused while the tab is hidden; gives up after two hours (a
    // reload restarts it). GET /api/me/onboarding-status is a pure read.
    if (card.getAttribute('data-onboarded') !== 'true') {
        var POLL_MS = 5000;
        var POLL_MAX_MS = 2 * 60 * 60 * 1000;
        var pollStarted = Date.now();
        var pollTimer = null;
        var pollOnboarding = function () {
            if (document.visibilityState === 'hidden') { return; }
            if (Date.now() - pollStarted > POLL_MAX_MS) { clearInterval(pollTimer); return; }
            fetch('/api/me/onboarding-status', { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
                .then(function (resp) { return resp.ok ? resp.json() : null; })
                .then(function (data) {
                    if (data && data.onboarded) {
                        clearInterval(pollTimer);
                        window.location.assign(window.location.pathname + '?installed=1');
                    }
                })
                .catch(function () { /* transient — the next tick retries */ });
        };
        pollTimer = setInterval(pollOnboarding, POLL_MS);
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') { pollOnboarding(); }
        });
    } else if (/(?:^|[?&])installed=1(?:&|$)/.test(window.location.search)) {
        // Arrived here from the live switch: open the collapsed setup panel so
        // "Workspace installed … try:" is the first thing on screen.
        var disclosure = document.getElementById('agent-setup-disclosure');
        if (disclosure) {
            disclosure.open = true;
            if (disclosure.scrollIntoView) { disclosure.scrollIntoView({ block: 'start' }); }
        }
    }
```

- [ ] **Step 4: One default folder on `/home` and `/setup-advanced`**

In `home_not_onboarded.html` change every folder path (grep `Desktop` and touch only paths; leave "Claude Desktop", "Claude Code (Desktop app)" and "Cowork" product text alone):

- `~/Desktop/{{ workspace_dir }}` → `~/{{ workspace_dir }}` (lines 87, 174, 186 ×2, 227, 242, 245, 392, 414, 461, 692, 742 and any other hit)
- `$HOME\Desktop\{{ workspace_dir }}` → `$HOME\{{ workspace_dir }}` (lines 190 ×2, 231)
- `%USERPROFILE%\Desktop\{{ workspace_dir }}` → `%USERPROFILE%\{{ workspace_dir }}` (line 174)
- `/Users/yourname/Desktop/{{ workspace_dir }}` → `/Users/yourname/{{ workspace_dir }}` (line 242)
- line 720: "Open the `{{ workspace_dir }}` folder on your Desktop in Claude Code" → "Open the `{{ workspace_dir }}` folder in your home directory in Claude Code"
- the step-2 recommendation callout (lines 171–177) becomes:

```html
            <div class="callout-rec">
                <strong>My recommendation: your home folder.</strong>
                <code>~/{{ workspace_dir }}</code> on macOS and Linux, <code>%USERPROFILE%\{{ workspace_dir }}</code> on Windows &mdash;
                the same folder the setup prompt above uses. Desktop and Documents are often cloud-synced,
                and this workspace holds company data. The install works anywhere you choose.
            </div>
```

- the lede at line 87: `Everything lives in <code>~/{{ workspace_dir }}</code>`
- the callout-hint (lines 419–423): "You're done when the script finishes. This page switches to the installed view on its own once `agnes onboard` reports success."
- the finish strip (lines 445–449): "Waiting for your first <code>agnes pull</code> &mdash; this page updates on its own when <code>agnes onboard</code> finishes."

In `setup_advanced.html` change the folder paths at lines 296, 312 (twice), 340, 344, 346, 367, 371, 381, 385, 529, 553, 555 (`~/Desktop/{{ workspace_dir }}` → `~/{{ workspace_dir }}`) and 558 (`$env:USERPROFILE\Desktop\{{ workspace_dir }}` → `$env:USERPROFILE\{{ workspace_dir }}`). Lines 295, 329, 330 name the product and stay.

- [ ] **Step 5: Styles**

Append to `app/web/static/css/home.css`, using the same tokens the existing `.agent-tile` / `.agent-panel-hint` rules in this file use (read them first; the names below are the expected ones — substitute if the file uses different `--ds-*` names):

```css
/* "Don't have an AI agent yet?" pre-step above the picker */
.agent-prestep {
    margin: 0 0 14px;
    border: 1px solid var(--ds-border);
    border-radius: 10px;
    background: var(--ds-surface);
}
.agent-prestep-summary {
    cursor: pointer;
    padding: 10px 14px;
    font-weight: 600;
    color: var(--ds-text);
}
.agent-prestep-body {
    padding: 0 14px 12px;
    display: grid;
    gap: 12px;
}
.agent-prestep-option { display: grid; gap: 8px; }
.agent-prestep-lede { margin: 0; color: var(--ds-text-secondary); }
.agent-link-button {
    background: none;
    border: 0;
    padding: 0;
    font: inherit;
    color: var(--ds-primary);
    text-decoration: underline;
    cursor: pointer;
}
```

- [ ] **Step 6: Run the page tests and the contract guards**

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_home_agent_picker.py tests/test_web_home_page.py tests/test_setup_advanced_page.py tests/test_design_system_contract.py tests/test_brand_prose_sweep.py tests/test_web_ui.py -q -p no:cacheprovider -n 4`
Expected: PASS. `test_step2_windows_command_is_single_line` asserts `New-Item -ItemType Directory` + `Set-Location` on one line — still true with the new path. If a test pins a `Desktop/` path literally, update the expectation (the test documents the default, not the folder name).

- [ ] **Step 7: Commit**

```bash
git add app/web/templates/_agent_setup.jinja app/web/templates/_install_claude_code.html app/web/templates/home_not_onboarded.html app/web/templates/setup_advanced.html app/web/static/css/home.css tests/test_home_agent_picker.py tests/test_web_home_page.py tests/test_setup_advanced_page.py
git commit -m "feat(home): live completion switch, pre-step for people without an agent, one default workspace folder"
```

**Report bullets:** (Added) `/home` switches to the installed view on its own when `agnes onboard` finishes — it polls `GET /api/me/onboarding-status` every few seconds while the guide is open and opens the "Workspace installed … try:" panel on arrival; a collapsed "Don't have an AI agent yet?" pre-step above the picker offers the Claude Code installer or a no-install connector route. (Changed) One default workspace folder, `~/<workspace_dir>` (`~/Agnes`), on `/home` (picker, manual guide), `/how-it-works` and `/setup-advanced`; `~/Desktop/…` is gone.

---

### Task 4: Admin preview of the install prompt as `/llms.txt`, plus writing guidance

**Files:**
- Modify: `app/web/setup_instructions.py` (`resolve_llms_txt`, lines 851–915; `_onboard_lines` line 551)
- Modify: `app/api/prompts.py` (`PreviewRequest` line 260; `preview_prompt` lines 515–545)
- Modify: `app/web/templates/admin_prompts.html` (card literal line 100; actions lines 126–131; JS after the `preview` handler at ~line 393)
- Test (modify): `tests/test_admin_prompts.py`, `tests/test_llms_txt.py`

**Interfaces:**
- Produces: `render_llms_txt(*, server_url: str, instance_brand: str | None, override_content: str | None, strict: bool = False) -> str` (pure); `resolve_llms_txt(conn, *, server_url, instance_brand=None)` keeps its signature and behaviour.
- Produces: `POST /api/admin/prompts/install/preview` accepts `{"content": str, "surface": "setup" | "llms_txt"}`; `llms_txt` returns the whole `/llms.txt` document as an agent would fetch it; `400 surface_not_applicable` for any other kind.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_admin_prompts.py` (uses its `admin_client` fixture and `_hdr`):

```python
def test_install_preview_as_llms_txt_renders_the_whole_document(admin_client):
    """The editor's second preview shows the override exactly as an agent
    fetches it from GET /llms.txt: fixed preamble + rendered override +
    the fixed "When it is done" section — for unsaved text."""
    client, token = admin_client
    r = client.post(
        "/api/admin/prompts/install/preview",
        json={"content": "MARKER-{{ server.url }}", "surface": "llms_txt"},
        headers=_hdr(token),
    )
    assert r.status_code == 200, r.text
    doc = r.json()["content"]
    assert "MARKER-http://testserver" in doc
    assert "## When it is done" in doc
    # nothing was saved
    assert client.get("/api/admin/prompts/install", headers=_hdr(token)).json()["content"] in (None, "")


def test_llms_txt_preview_is_install_only(admin_client):
    client, token = admin_client
    r = client.post(
        "/api/admin/prompts/workspace/preview",
        json={"content": "x", "surface": "llms_txt"},
        headers=_hdr(token),
    )
    assert r.status_code == 400


def test_llms_txt_preview_reports_a_broken_template(admin_client):
    client, token = admin_client
    r = client.post(
        "/api/admin/prompts/install/preview",
        json={"content": "{% if %}", "surface": "llms_txt"},
        headers=_hdr(token),
    )
    assert r.status_code == 400


def test_setup_preview_is_unchanged_by_default(admin_client):
    client, token = admin_client
    r = client.post(
        "/api/admin/prompts/install/preview",
        json={"content": "MARKER-{{ server.url }}"},
        headers=_hdr(token),
    )
    assert r.status_code == 200
    assert r.json()["content"] == "MARKER-http://testserver"


def test_admin_prompts_page_offers_the_llms_txt_preview_and_guidance(admin_client):
    client, token = admin_client
    body = client.get("/admin/prompts", headers=_hdr(token)).text
    assert 'data-action="preview-llms"' in body
    assert "/llms.txt" in body
    assert "documentation" in body.lower()
```

Append to `tests/test_llms_txt.py`:

```python
class TestRenderLlmsTxt:
    def test_pure_renderer_matches_the_route(self, seeded_app):
        from app.web.setup_instructions import render_llms_txt

        served = seeded_app["client"].get("/llms.txt").text
        assert render_llms_txt(server_url="http://testserver", instance_brand=None, override_content=None) == served

    def test_strict_reraises_a_broken_override(self):
        import pytest
        from jinja2 import TemplateError

        from app.web.setup_instructions import render_llms_txt

        with pytest.raises(TemplateError):
            render_llms_txt(server_url="http://x", instance_brand=None, override_content="{% if %}", strict=True)

    def test_lenient_falls_back_to_the_default_body(self):
        from app.web.setup_instructions import render_llms_txt

        doc = render_llms_txt(server_url="http://x", instance_brand=None, override_content="{% if %}")
        assert "agnes onboard" in doc
```

If `/llms.txt` renders with a brand from instance config in the test environment, pass that brand (`from app.instance_config import get_instance_brand`) in the first test so both sides agree.

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_admin_prompts.py tests/test_llms_txt.py -q -p no:cacheprovider -n 4`
Expected: the new tests FAIL (`render_llms_txt` missing; `surface` ignored, so the workspace preview returns 200).

- [ ] **Step 2: Split the renderer**

In `app/web/setup_instructions.py` replace `resolve_llms_txt` (lines 851–915) with the two functions below. Move the existing `preamble`, `agent_notes` and `confirm` string literals and the `_default_llms_txt_body` fallback into `render_llms_txt` unchanged:

```python
def render_llms_txt(
    *,
    server_url: str,
    instance_brand: str | None,
    override_content: str | None,
    strict: bool = False,
) -> str:
    """Pure renderer behind `GET /llms.txt` and the admin editor's preview.

    Structure: a fixed preamble (what the document is, that the setup code
    rides the chat message, idempotence) + the install/onboard body + a fixed
    "When it is done" section. The body is the admin's install-prompt
    override when one is given — rendered through the same sandboxed Jinja2
    pipeline as `/setup` (`make_prompt_env()` + `build_context(user=None)` +
    `_sanitize_banner_html()`), so one authored prompt serves both surfaces —
    otherwise `_default_llms_txt_body()`.

    ``strict=True`` (the preview) re-raises a broken override so the editor
    can show the error; the live route stays lenient and falls back to the
    default body with a warning, as before.
    """
    from src.prompt_render import make_prompt_env
    from src.welcome_template import _sanitize_banner_html, build_context

    brand = instance_brand or "Agnes"

    preamble = ...  # the existing literal, verbatim

    body: str | None = None
    if override_content:
        try:
            env = make_prompt_env()
            template = env.from_string(override_content)
            ctx_vars = build_context(user=None, server_url=server_url)
            body = _sanitize_banner_html(template.render(**ctx_vars))
        except TemplateError as exc:
            if strict:
                raise
            logger.warning("render_llms_txt: override render failed (%s); falling back to default", exc)
            body = None
    if body is None:
        body = _default_llms_txt_body(server_url, brand)

    agent_notes = ""  # the existing literal, verbatim

    confirm = ...  # the existing literal, verbatim

    return preamble + body + agent_notes + confirm


def resolve_llms_txt(conn, *, server_url: str, instance_brand: str | None = None) -> str:
    """Render the body served at `GET /llms.txt`: the admin override from
    `resolve_prompt("install", conn)` when one is configured, else the
    default — see `render_llms_txt` for the structure."""
    from src.initial_workspace import resolve_prompt

    override_content, _mode = resolve_prompt("install", conn)
    return render_llms_txt(server_url=server_url, instance_brand=instance_brand, override_content=override_content)
```

(The three `...` above mean "the literal already in the file, moved without change" — they are not placeholders to invent.)

Also change `_onboard_lines` line 551 from `"   (the install guide suggested ~/Desktop/{workspace_dir}).",` to `"   (the install guide suggested ~/{workspace_dir}).",`.

- [ ] **Step 3: The preview surface**

In `app/api/prompts.py`:

```python
class PreviewRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=200_000)
    # "setup": the prompt as /setup renders it for THIS admin (today's preview).
    # "llms_txt": the whole GET /llms.txt document an agent fetches — install
    # prompt only, anonymous context, fixed preamble and closing section.
    surface: Literal["setup", "llms_txt"] = "setup"
```

(Add `Literal` to the `typing` import if it is not already there.)

In `preview_prompt`, directly after `_validate_kind(kind)`:

```python
    if payload.surface == "llms_txt":
        if kind != "install":
            raise HTTPException(
                status_code=400,
                detail={"error": "surface_not_applicable", "hint": "only the install prompt is served as /llms.txt"},
            )
        from app.instance_config import get_instance_brand
        from app.web.setup_instructions import render_llms_txt

        try:
            rendered = render_llms_txt(
                server_url=str(request.base_url).rstrip("/"),
                instance_brand=get_instance_brand(),
                override_content=payload.content,
                strict=True,
            )
        except TemplateError as e:
            raise HTTPException(status_code=400, detail=f"Template invalid: {e}")
        return {"content": rendered}
```

(Match the file's existing `HTTPException` detail style — if the other 400s in this file use a plain string, use `detail="surface_not_applicable: only the install prompt is served as /llms.txt"` instead.)

- [ ] **Step 4: The editor**

In `admin_prompts.html`:

Line 100, the install card literal `'sub'`: `'The setup guide an analyst\'s agent follows. One text, served twice: /setup (signed in, with the person\'s login) and /llms.txt (public, no secrets — what an agent fetches from the two-line prompt on /home).'`

In the `.prompt-actions` div (lines 126–131), after the existing Preview button:

```jinja
        {% if card.kind == 'install' %}
        <button type="button" class="btn btn-secondary" data-action="preview-llms" title="The whole /llms.txt document an agent fetches — anonymous context, fixed preamble and closing section">Preview as /llms.txt</button>
        {% endif %}
```

After the `.prompt-meta` div inside the editor pane, for the install card only:

```jinja
      {% if card.kind == 'install' %}
      <details class="prompt-guidance">
        <summary>Writing the install prompt</summary>
        <ul>
          <li>Write it as <strong>documentation</strong> of what the setup consists of (requirements, what changes on the computer, the steps, how to verify), not as orders to a model. The authority to act comes from the person's own message; text that addresses the model about the person reads as an injection attempt to some agents.</li>
          <li>On <code>/llms.txt</code> your text replaces the whole middle of the document; the preamble and the "When it is done" section are fixed. Use <em>Preview as /llms.txt</em> to see exactly what an agent fetches.</li>
          <li>Variables: <code>{{ '{{ server.url }}' }}</code>, <code>{{ '{{ server.hostname }}' }}</code>, <code>{{ '{{ instance.name }}' }}</code>, <code>{{ '{{ today }}' }}</code>. <code>{{ '{{ user }}' }}</code> is set on <code>/setup</code> and empty on <code>/llms.txt</code> — guard it with <code>{{ '{% if user %}' }}</code>. Never write a token placeholder; the CLI exchanges the person's one-time setup code itself.</li>
        </ul>
      </details>
      {% endif %}
```

Add a small style block in the page's existing `head_extra` styles: `.prompt-guidance { margin-top: 10px; font-size: 13px; color: var(--ds-text-secondary); } .prompt-guidance summary { cursor: pointer; } .prompt-guidance li { margin: 4px 0; }`.

In the JS, right after the `[data-action="preview"]` handler (ends ~line 393):

```js
    var previewLlms = card.querySelector('[data-action="preview-llms"]');
    if (previewLlms) {
      previewLlms.addEventListener('click', async function () {
        const r = await api('POST', base + '/preview', { content: cm.getValue(), surface: 'llms_txt' });
        if (!r.ok) { setStatus(statusEl, detailHint(r.data), false); return; }
        const w = window.open('', '_blank');
        if (w) { w.document.body.innerText = r.data.content; }
        setStatus(statusEl, 'Preview opened (as /llms.txt)', true);
      });
    }
```

- [ ] **Step 5: Run the tests**

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_admin_prompts.py tests/test_llms_txt.py tests/test_prompts_divergence.py tests/test_admin_prompts_reset_confirm.py tests/test_web_ui.py tests/test_design_system_contract.py -q -p no:cacheprovider -n 4`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/web/setup_instructions.py app/api/prompts.py app/web/templates/admin_prompts.html tests/test_admin_prompts.py tests/test_llms_txt.py
git commit -m "feat(admin): preview the install prompt as /llms.txt, with writing guidance"
```

**Report bullet (Added):** `/admin/prompts` previews the install prompt exactly as an agent fetches it from `/llms.txt` (`POST /api/admin/prompts/install/preview` with `"surface": "llms_txt"`), and the editor explains the documentation voice, the available variables and that the override replaces the whole middle of the document.

---

### Task 5: Guard the single default folder; update the spec and the changelog fragment

Depends on Tasks 1–4 (the guard scans files they fix).

**Files:**
- Create: `tests/test_workspace_folder_default.py`
- Modify: `docs/superpowers/specs/2026-09-03-universal-setup-prompt-design.md` (§8 table lines 200–214; §12 P10 row ~line 344; add a "Revision 4" subsection before §13)
- Modify: `changelog.d/universal-setup-prompt.md` (append)

- [ ] **Step 1: Write the guard**

Create `tests/test_workspace_folder_default.py`:

```python
"""One default workspace folder: ``~/<workspace_dir>`` (``~/Agnes``).

The universal setup prompt on /home names ``~/<workspace_dir>``; the legacy
guide, the CLI hints and the reference pages used to say
``~/Desktop/<workspace_dir>``. Two defaults on one page sent people to two
folders (spec §12, P10). This scan keeps every shipped surface on the one
default. The product name "Claude Desktop" is unaffected — the pattern needs
a path prefix before and a separator after "Desktop"."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = (
    ROOT / "app" / "web",
    ROOT / "cli",
    ROOT / "src" / "_bundled_seed",
)
SUFFIXES = {".py", ".html", ".jinja", ".tmpl", ".md"}
PATTERN = re.compile(r"(?:~|\$HOME|%USERPROFILE%|\$env:USERPROFILE|/Users/[a-z]+)[/\\]Desktop[/\\]")


def _files():
    for base in SCAN:
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in SUFFIXES:
                yield path


def test_no_desktop_workspace_default_survives():
    hits = []
    for path in _files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if PATTERN.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()[:110]}")
    assert not hits, "the workspace default is ~/<workspace_dir>; change these to match:\n" + "\n".join(hits)
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_workspace_folder_default.py -q -p no:cacheprovider`
Expected: PASS on the integrated branch. If it lists a hit that Tasks 1–4 did not cover and it IS a workspace-folder default, fix that line the same way; if it is something else (an unrelated path in a comment), narrow `SCAN`/`PATTERN` with a one-line reason in the test rather than allow-listing silently.

- [ ] **Step 2: Spec and fragment**

In the spec §8 table replace the rows for P1, P3, P4, P5 with:

```markdown
| P1 | Collapsed "Don't have an AI agent yet?" pre-step above the picker: the Claude Code installer (shared partial with the legacy guide) or a no-install route that selects a connector tile | S | **done** (PR #2344) |
| P3 | `/admin/prompts`: "Preview as /llms.txt" renders the unsaved override through the same pipeline as `GET /llms.txt`; writing guidance (documentation voice, variables, whole-body replacement) on the card | S | **done** (PR #2344) |
| P4 | `GET /api/me/onboarding-status` + a light poll on the not-onboarded `/home`; the page switches to the installed view and opens "Try it out" when `agnes onboard` flips the flag | M | **done** (PR #2344) |
| P5 | One registry (`app/web/agent_registry.py`) renders the `/home` picker, the `/how-it-works#connect` tab strip + panels (`_connect/<id>.html`) and the `/mcp-connect` tab strip; `/setup-advanced` is a reference document, not a tool list — only its folder default was aligned | M | **done** (PR #2344) |
```

Change P2's row status to `closed — revision 3 (the seed is narrowed instead; no permission-changing launch line)`. In §12's follow-up table set P10 to `**done** (PR #2344) — one default folder everywhere, guarded by tests/test_workspace_folder_default.py`.

Add before `## 13. Open questions for review`:

```markdown
**Revision 4 — follow-ups landed (2026-09-08)**

P1, P3, P4, P5 and P10 shipped on the PR branch (see §8/§12 statuses). Also:
`agnes onboarded status` reads the new endpoint instead of scraping `/home`;
`agnes onboard` hands `init` the legacy bootstrap token file only when it
exists, so a setup-code sign-in no longer prints the old "Get your token"
recovery note. Connector tab ids on `/how-it-works` follow the registry
(`claude-ai`, `vscode-copilot`). Not done, by choice: P6–P9 (deep links,
admin-first org publication, "Ask now", HTTPS checklist) — none is on the
Claude Code path this revision targets.
```

Append to `changelog.d/universal-setup-prompt.md`, under the existing `### Added` heading (as further bullets) and `### Changed` heading respectively — the fragment format allows each heading once, so add the bullets to the existing sections rather than repeating the headings:

Added:
```markdown
- **`/home` notices when the install finishes.** While the guide is open the
  page polls `GET /api/me/onboarding-status` (new, a pure self-scoped read)
  every few seconds and, once `agnes onboard` has flipped the flag, switches
  to the installed view and opens the "Workspace installed … try:" panel on
  its own. A collapsed "Don't have an AI agent yet?" pre-step above the agent
  picker offers the Claude Code installer or a no-install route via the
  connector tiles.
- **Admins can preview the install prompt as `/llms.txt`.** `/admin/prompts`
  gains "Preview as /llms.txt" (`POST /api/admin/prompts/install/preview` with
  `"surface": "llms_txt"`), rendering the unsaved override exactly as an agent
  fetches it, plus writing guidance: documentation voice, the available
  variables, and that the override replaces the whole middle of the document.
```

Changed:
```markdown
- **One registry drives every tool list.** The tabs on `/how-it-works#connect`
  and `/mcp-connect` are rendered from the same `app/web/agent_registry.py` as
  the `/home` picker; per-tool connector steps live in `_connect/<agent id>.html`.
  Tab ids follow the registry — `claude-ai` and `vscode-copilot` replace
  `claude-web` and `vscode` — and `/how-it-works?tool=<id>` opens that tab.
- **One default workspace folder, `~/<workspace_dir>` (`~/Agnes`).** The legacy
  guide on `/home`, the CLI tutorial on `/how-it-works`, `/setup-advanced` and
  the CLI hints all said `~/Desktop/<workspace_dir>`; they now match the setup
  prompt. Guarded by `tests/test_workspace_folder_default.py`.
- **`agnes onboarded status`** reads `GET /api/me/onboarding-status` instead of
  scraping `/home`, and `agnes onboard` no longer prints the legacy
  "--token-file … does not exist … 'Get your token' step" note after a
  setup-code sign-in.
```

Run: `/Users/padak/github/agnes-the-ai-analyst/.venv/bin/pytest tests/test_changelog_integrity.py tests/test_workspace_folder_default.py -q -p no:cacheprovider && /Users/padak/github/agnes-the-ai-analyst/.venv/bin/python scripts/verify_syncmap.py`
Expected: PASS and `verify-syncmap: clean`.

- [ ] **Step 3: Commit**

```bash
git add tests/test_workspace_folder_default.py docs/superpowers/specs/2026-09-03-universal-setup-prompt-design.md changelog.d/universal-setup-prompt.md
git commit -m "test(onboarding): guard the single default workspace folder; record the landed follow-ups"
```

---

## Integration gate (after all tasks)

1. `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q` — green, or every failure explained as pre-existing (confirm on `origin/main`).
2. `.venv/bin/python scripts/verify_syncmap.py` — clean.
3. End to end on the local instance (`agnes-dev`, port 9000): `POST /api/me/onboarded {"onboarded": false}` for the dev user → `/home` shows the guide with `data-onboarded="false"` → run `scratchpad/e2e-setup-code.sh` → within one poll interval the page (in the browser pane) is on the installed view with the disclosure open.
4. `/agnes-review` on the unified diff; fix or answer every finding.
