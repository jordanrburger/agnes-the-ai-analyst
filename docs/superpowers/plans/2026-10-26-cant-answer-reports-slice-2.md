# Can't-Answer Reports, slice 2 (the reporter's side) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A reporter can list their own Can't-Answer Reports with the state of each, is told when a Data Request they reported is added or declined, and agents are told by the workspace prompt to file and tell.

**Architecture:** One read method on the slice 1 repository joins a reporter's own report rows to their destination's state. One route serves it, the CLI and an MCP tool call it, and the resolution route notifies reporters after it commits. The workspace prompt gains one paragraph, rendered only while the switch is on.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Typer, the MCP foundation tools, Jinja (`config/claude_md_template.txt`).

**Spec:** `docs/superpowers/specs/2026-10-25-cant-answer-report-design.md` (PR #5589), §3, §6 and slice 2 in §7. Slice 1 is PR #5621. **Start this branch only once #5621 has merged**: it builds on `src/repositories/cant_answer_reports_pg.py`, `app/api/cant_answer.py` and the `cant_answer_reports` switch. Branch from `origin/main` with `--no-track`.

## Rulings (2026-10-26)

Decided within ruling C3, each as the choice that reveals least:

- **S2-1:** A Data Request closed as a duplicate sends no notice. The reporter's row follows the surviving request's state, because telling them it merged would reveal that someone else asked.
- **S2-2:** A reporter sees the closing note on data requests only. A definition report shows its state alone, because the semantic-issue resolve flow never warned admins that a reporter could read its note.
- **S2-3:** The resolution notice links to the "When a table is missing" section of the user docs, never to a table, because an added table may be one the reporter cannot read.

## Global Constraints

- Everything stays behind the rollout switch `cant_answer_reports`. With it off, the new route answers `404 cant_answer_reports_disabled`, the new MCP tool is hidden (add it to `CANT_ANSWER_TOOL_NAMES`), and the prompt paragraph is not rendered.
- Ruling C3: a reporter sees only their own reports, the state of the request each one went to, and that request's closing note. They never see a count, another person's words, or the request's subject.
- The closing note is shown for data requests only. A definition report shows its state alone, because the semantic-issue resolve flow never warned admins that reporters could read its note.
- A request closed as **duplicate** sends no notice. The reporter's row follows its report to the surviving request, since the merge already re-points `destination_id`. Telling them it merged would reveal that someone else asked.
- No new environment variable, no comments in code, Postgres-only and no migration: every column needed already exists.
- PR body: `Refs TEAG-293`, no customer names, no mention of sessions or agents.

## Review Focus

1. A report whose request was merged into another: the reporter sees the surviving request's state, never the other request's `what`. Test in Task 1.
2. A reporter who filed twice into one request gets one notice, not two. Test in Task 2.
3. An admin who is also a reporter is notified for their own report like anyone else. Covered by Task 2's test fixture, where the admin also files.
4. A report filed through an agent principal is listed under the person it was filed for, never the agent owner when a caller exists. Slice 1's `_reporter` already decides that, and Task 1 only reads by `user_id`.
5. The notice must not fail the resolution. A notification error is logged and swallowed, as `certification_requests._notify_resolution` does. Test in Task 2.

---

### Task 1: The reporter's own list (REST, CLI, MCP)

**Files:**
- Modify: `src/repositories/cant_answer_reports_pg.py`: add `reports_of_user`.
- Modify: `app/api/cant_answer.py`: add `GET /api/cant-answer-reports` and its response models.
- Modify: `cli/commands/report.py`: add the `cant-answer-list` command (Typer cannot hang a subcommand under `cant-answer`, so the CLI form is `agnes report cant-answer-list`).
- Modify: `app/api/mcp/foundation_tools.py`: add the `cant_answer_reports_list` tool; add it to `FOUNDATION_TOOL_NAMES` and `CANT_ANSWER_TOOL_NAMES`, not to `ADMIN_GATED_TOOL_NAMES`.
- Modify: `src/mcp_tooling.py` (title "List My Can't-Answer Reports"), `src/audit_posture.py` (`READ_POSTURE` and `MCP_TOOL_POSTURE`: `exempt:self`), `tests/test_documentation_api_triple_surface.py` (no change: its cohort keys by path, and `/api/cant-answer-reports` is already in it; name the list pair in the PR body), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py` (extend `TestCantAnswerReportsSmoke`), then run `make update-openapi-snapshot`.
- Test: `tests/db_pg/test_cant_answer_reports_api.py`.

**Interfaces:**
- Produces: `CantAnswerReportsPgRepository.reports_of_user(user_id: str, *, limit: int, offset: int) -> tuple[list[dict], bool]`. Each dict has `id, missing, question, what, detail, table_ids, connector, created_at, state` (`open | added | duplicate | declined` for data, `open | resolved` for definition), `resolved_at`, and `closing_note` (data requests only, else `None`). It is newest first.
- Produces: `GET /api/cant-answer-reports?limit=1..200&offset=` → `{items, has_more}`, for any caller `_reporter` accepts, gated by `require_cant_answer_reports`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_reporter_lists_only_their_own_reports(env):
    client, admin_token, analyst, analyst2 = env
    _report(client, analyst)
    _report(client, analyst2, question="Refunds by market?")
    mine = client.get(FILE, headers=_h(analyst)).json()["items"]
    assert [r["question"] for r in mine] == ["How many refunds per country last week?"]
    assert set(mine[0]) >= {"state", "closing_note"} and "people" not in mine[0]

def test_a_merged_report_shows_the_surviving_request_without_its_words(env):
    client, admin_token, analyst, analyst2 = env
    _report(client, analyst, what="refunds per day by country")
    _report(client, analyst2, what="daily refund counts per market")
    items = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    keep, merge = items[0]["id"], items[1]["id"]
    client.post(f"{QUEUE}/{merge}/resolve", json={"resolution": "duplicate", "duplicate_of": keep}, headers=_h(admin_token))
    client.post(f"{QUEUE}/{keep}/resolve", json={"resolution": "declined", "note": "Not ours"}, headers=_h(admin_token))
    for token in (analyst, analyst2):
        [row] = client.get(FILE, headers=_h(token)).json()["items"]
        assert row["state"] == "declined" and row["closing_note"] == "Not ours"
    assert client.get(FILE, headers=_h(analyst2)).json()["items"][0]["what"] == "daily refund counts per market"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `pytest tests/db_pg/test_cant_answer_reports_api.py -k "lists_only or merged_report" -q`
Expected: FAIL. The GET answers 405.

- [ ] **Step 3: Implement `reports_of_user`, the route, the CLI command and the MCP tool**

The SQL uses two `LEFT JOIN`s from `cant_answer_reports r`. The first is `improvement_proposals p ON r.destination_kind = 'data_request' AND p.id = r.destination_id`, which gives `p.status` and `p.decision_note`. The second is `semantic_feedback f ON r.destination_kind = 'semantic_feedback' AND f.id = r.destination_id`, which gives `f.status` only. It filters on `WHERE r.user_id = :u` and pages with `LIMIT :limit + 1`. Map the data state with the existing `_state`. Never select `p.subject`. The CLI prints `state  created  question` per row, with `--json`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/db_pg/test_cant_answer_reports_api.py tests/db_pg/test_endpoints_smoke.py -k "cant_answer or CantAnswer or lists_only or merged_report" -q`
Expected: PASS.

- [ ] **Step 5: Run the guards the lanes deselect, then commit**

Run: `pytest tests/test_documentation_api_triple_surface.py tests/test_mcp_tool_parity.py tests/test_audit_read_posture.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py -q`
Expected: PASS.

```bash
git add -A && git commit -m "feat: a reporter lists their own Can't-Answer Reports"
```

### Task 2: Tell reporters when their data request is added or declined

**Files:**
- Modify: `app/api/cant_answer.py`: add `_notify_reporters(row: dict, resolution: str) -> None`, called by `resolve_data_request` after `repo.resolve` returns.
- Modify: `src/repositories/cant_answer_reports_pg.py`: add `reporters_of(request_id: str) -> list[dict]`. It returns one row per distinct `user_id`, with that user's earliest report's `what`.
- Modify: `app/notifications.py`: add `"data_request_resolved": "You reported that this data was missing"` to the reason map beside `certification_request_resolved`.
- Modify: `web/src/features/notifications/kinds.ts`: add a label for `data_request_resolved`, in the Updates zone and not in `NEEDS_YOU_KINDS`.
- Modify: `web/src/features/improvement/DataRequestResolveDialog.tsx`: the note's help text becomes "The people who reported it see this note when you add or decline it."
- Test: `tests/db_pg/test_cant_answer_reports_api.py`.

**Interfaces:**
- Consumes: `CantAnswerReportsPgRepository.resolve(...)` from slice 1, and `app.notifications.publish_notification(user_id, payload)`.
- Produces: one notification per distinct reporter, with this payload:
  - `kind`: `data_request_resolved`
  - `title`: "Your data request was added" or "Your data request was declined"
  - `body`: that reporter's own `what`, then ` · ` and the note when there is one
  - `event_key`: `data_request:<id>:resolved:<user_id>`
  - `url`: `/documentation/finding-data#when-a-table-is-missing`
  - `target_type`: `data_request`, `target_id`: the request id

- [ ] **Step 1: Write the failing tests**

```python
def test_reporters_are_told_once_each_and_in_their_own_words(env, monkeypatch):
    sent = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda uid, p: sent.append((uid, p)))
    client, admin_token, analyst, analyst2 = env
    _report(client, analyst)
    _report(client, analyst, question="And per region?")
    _report(client, analyst2, what="Daily refunds, by country!")
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    client.post(f"{QUEUE}/{request['id']}/resolve", json={"resolution": "declined", "note": "Not ours"}, headers=_h(admin_token))
    assert sorted(uid for uid, _ in sent) == ["analyst1", "analyst2"]
    assert {p["body"] for _, p in sent} == {"daily refunds by country · Not ours", "Daily refunds, by country! · Not ours"}

def test_a_duplicate_tells_nobody_and_a_notice_failure_does_not_fail_the_resolution(env, monkeypatch):
    client, admin_token, analyst, analyst2 = env
    def boom(uid, p):
        raise RuntimeError("down")
    monkeypatch.setattr("app.notifications.publish_notification", boom)
    _report(client, analyst, what="a")
    _report(client, analyst2, what="b")
    keep, merge = [i["id"] for i in client.get(QUEUE, headers=_h(admin_token)).json()["items"]]
    assert client.post(f"{QUEUE}/{merge}/resolve", json={"resolution": "duplicate", "duplicate_of": keep}, headers=_h(admin_token)).status_code == 200
    assert client.post(f"{QUEUE}/{keep}/resolve", json={"resolution": "added"}, headers=_h(admin_token)).status_code == 200
```

- [ ] **Step 2: Run them to verify they fail**

Run: `pytest tests/db_pg/test_cant_answer_reports_api.py -k "told_once or tells_nobody" -q`
Expected: FAIL. Nothing is sent.

- [ ] **Step 3: Implement `reporters_of` and `_notify_reporters`**

Skip a `duplicate` resolution. Wrap the loop in `try`/`except Exception` and log a warning, as `certification_requests._notify_resolution` does.

- [ ] **Step 4: Run them to verify they pass, then run the web checks for the touched TS**

Run: `pytest tests/db_pg/test_cant_answer_reports_api.py -q`, then `pnpm --dir web typecheck && pnpm --dir web lint`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: tell reporters when their data request is added or declined"
```

### Task 3: The workspace prompt tells agents to file and tell

**Files:**
- Modify: `src/claude_md.py`: add `"cant_answer_reports": {"enabled": switch_value("cant_answer_reports")}` to the render context, beside `"graph"` (the switch alone, as it alone hides the tool).
- Modify: `config/claude_md_template.txt`: document the new context variable in the header comment, and add the paragraph below after the `flag_semantic_issue` paragraph, inside `{% if cant_answer_reports.enabled %}…{% endif %}`.
- Modify: `cli/skills/agnes-data-querying.md`: add one line in its "when you cannot answer" guidance, pointing at `agnes report cant-answer` (laptop) and `report_cant_answer` (MCP).
- Modify: `docs/agent-workspace-prompt.md`: add the context variable.
- Leave `app/initial_workspace_default/CLAUDE.md` unchanged: with the switch off by default, the template's `is_sandbox=True` render has no paragraph, which is what `test_sandbox_render_section_does_not_drift` pins.
- Test: `tests/test_chat_answer_provenance_and_charts.py`, which already renders the shipped template through `_rendered_server_default_claude_md`.

Exact paragraph:

```
When you looked and cannot answer because the data is not in {{ instance.name }}, or nothing
defines a term the question depends on, file it with `report_cant_answer`: the question, what is
missing (`data` or `definition`), a short name for it and where you looked, never an answer or a
guess. Then tell the person in your reply that you logged it for the admins. If the reply says it
was not logged, say that instead.
```

- [ ] **Step 1: Write the failing test**

```python
def test_the_file_and_tell_line_renders_only_while_the_switch_is_on(monkeypatch):
    from app import switches

    assert "report_cant_answer" not in _rendered_server_default_claude_md(is_sandbox=True)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "cant_answer_reports" or real(name))
    assert "report_cant_answer" in _rendered_server_default_claude_md(is_sandbox=True)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `pytest tests/test_chat_answer_provenance_and_charts.py -k file_and_tell -q`
Expected: FAIL.

- [ ] **Step 3: Add the context key, the template paragraph and the skill line**

- [ ] **Step 4: Run it and the prompt drift tests to verify they pass**

Run: `pytest tests/test_chat_answer_provenance_and_charts.py tests/test_chat_general_question_rails.py tests/test_admin_template_gates.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "feat: the workspace prompt tells agents to file and tell what is missing"
```

### Task 4: Language, docs and the PR

**Files:**
- Modify: `GLOSSARY.md`, in the **Data Request** entry, after "declined": add ", and the people who reported it are told when it is added or declined".
- Modify: `app/user_docs/finding-data.md`: add `agnes report cant-answer-list`, and say that you are told when a request is added or declined.
- Create: `changelog.d/5589-cant-answer-reports-slice-2.md` (`### Added`).

- [ ] **Step 1: Make the edits, then run the local gate**

Run: `python3 scripts/verify_syncmap.py`, then `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`
Expected: 0 blocking, and the lane passes.

- [ ] **Step 2: Run `/agnes-review --adversarial`**, fix what it finds, push with `HEAD:refs/heads/<branch>`, and open the PR. The body carries `Refs TEAG-293` and lists the tests as basic coverage plus security (C3). Do not arm auto-merge.
