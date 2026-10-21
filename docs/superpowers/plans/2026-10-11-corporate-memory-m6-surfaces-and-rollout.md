# Corporate memory rebuild — M6: surfaces, labelled corpus, re-checks, Impact and rollout

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the rebuilt corporate memory usable and measurable:
- reviewers work the whole improvement loop on one React page, `/admin/improvement`;
- users see and steer the items they receive on `/memory/items`;
- items prove they are still true through scheduled re-checks;
- a committed labelled corpus measures the pipeline against spec §10 criterion 2;
- the *Impact* tab gives the numbers criterion 7 asks for;
- an operator runbook turns it all on, on the development instance and then on the pilot.

**Architecture:**
- **Four mergeable PRs, in order** (see *The PR split*). PR 1 (corpus and harness) touches no product code and can start today. PRs 2 and 3 are product surfaces on the existing APIs plus a few new ones. PR 4 builds re-checks on M4's check runner, and adds *Loop health* and *Impact*.
- **One page, one route per tab.** `/admin/improvement` is a family of React routes that share a `SectionTabs` strip declared in `app/web/admin_nav.py`, the way `/admin/agents` does it: *Review*, *Memory items*, *Conflicts*, *Source gaps*, *Open questions*, *Loop health* and *Impact*. Each route is one archetype. Proposal and item pages are `DetailPage`s.
- **Reviewers who are not admins.** A domain curator reaches *Review*, *Memory items* and *Conflicts* through a new `memory_reviewer` access predicate (admin, or curator of at least one domain). The other tabs are admin-only, the same split as today's API.
- **One path for every change.** Answering an open question writes a memory signal, and so does reporting a problem with an item. Both are read by the improvement agent, which writes a proposal. Nothing on these pages writes an item except approval, which M2a already owns.
- **Re-checks are baseline-only evaluations.** An item's adopted checks run `k` times against the real bundle, which already delivers the item. They run through M4's executor, budget and lock, recorded as `memory_check_evaluations` rows with `trigger = 'recheck'` and an `item_id`. A check that stopped passing opens one `update` proposal carrying the failing run as evidence. An item with no use and no passing re-check in a configured window gets a `retire` proposal.
- **One corpus, two instruments.** The labelled corpus lives where the company-brain benchmark (CBB) spec puts its dataset, `scripts/bench_memory/cbb/`. It holds conversation files, per-conversation signal labels for criterion 2, and lesson files with questions in the CBB `expect` shape. PR 1's harness scores criterion 2 from these files. The CBB runner (#3840) reads the same files later.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core on Postgres, Alembic, Typer, the provider-agnostic `connectors/llm` extractor, M4's `ChatTurnExecutor`, React with TanStack Router and React Query, `openapi-fetch`, the `web/src/patterns` archetypes, pytest (`tests/db_pg`, `pg_engine_with_schema`), vitest.

**Spec:** `docs/superpowers/specs/2026-10-01-corporate-memory-rebuild-design.md` on `main` (merged in #3273).
- Sections: §5.6 (dismissals), §5.7 (attribution, re-checks, staleness), §5.10 (*Source gaps*, open questions), §7 (surfaces), §8.4 (the shared corpus), §10 criteria 2, 6, 7, 8 and 12, §12.2–12.3 (rollout), and rows 19, 21, 29, 32, 34 and 35 of §13.
- Roadmap row M6: `docs/superpowers/plans/2026-10-02-corporate-memory-m1-signals.md`.
- CBB: `docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md` (#3932), §1 decision 3, §4, §8 and §12 Q2.
- Pages: `docs/frontend-spa.md`, `web/src/patterns/README.md`, `.claude/rules/frontend-patterns.md` and `.claude/rules/frontend-decisions.md`.

**Tracking:** #3837, a sub-issue of #3258. Hand-offs covered: #3877 R4, R9 and D2, #3962's `recheck_items`, and #3837's item-backed chips follow-up (ruled out of scope below).

## Where M6 sits

| Milestone | State on 2026-10-11 | What M6 takes from it |
|---|---|---|
| M2a store and review (#3862) | merged | `/api/memory/proposals*` and `/api/memory/items*` with `_Reviewer` (admin, or a curator of a domain), `review.decide` (edit-then-approve), `review.retire_item`, `curation.curated_domain_ids`. |
| M2b improvement agent (#3874) | merged | `run_improvement`, the `{"only": "direct"}` job (`app/worker/kinds_corporate_memory.py::enqueue_direct_improvement`), `SKIPPED_KINDS = {"knowledge_missing"}` (R4), `normalise_statement`. |
| M3 delivery (#3961) | merged | `delivery.select_items` / `audience_for` / `DeliveryAudience`, `memory_item_usage` (chat corpus only), and the delivery regression slice (`tests/fixtures/memory_delivery/regression_slice.yaml`, `tests/db_pg/test_memory_delivery_slice_pg.py`). |
| M4 memory checks (#3836), branch `claude/corporate-memory-m4-memory-checks` | **PR being opened; migration on the branch is `0263_memory_checks` and will be renumbered to `0267` or later** | `memory_checks*` tables, `check_runner` (`_run_attempt`, `_close`, `CHECK_RUN_LOCK`, `LEASE_SECONDS`), `check_scoring.run_verdict`, `check_budget.budget_left`, `app/chat/check_executor.ChatTurnExecutor`, `checks.request_memory_checks`, `GET /api/memory/checks?item_id=`, `POST /api/memory/proposals/{id}/evaluations`, job kind `corporate-memory-check`. |
| M5a capture (#4022), M5b Kai notes (#4046) | merged | `memory_signals_repo().record_direct` (origin-keyed conflict index), `withdrawal.withdraw_evidence` returning `recheck_items`, which nothing acts on yet. |
| M7 part B (#4021) | merged | Legacy store gone. `/admin/corporate-memory` manages domains only. `/memory` (Jinja) lists domains. `/memory/d/{slug}` (Jinja) lists a domain's items. |
| Legacy cutover (#3827) | merged | Already done: with `corporate_memory_v2` on, the legacy jobs stop and the legacy server-config section is hidden. The roadmap row's "legacy jobs stop when the switch is on" needs nothing more from M6. |
| Semantic annotations slice 1 (#3979) | merged | `target_kind = "semantic_model"` proposals, `GET /api/admin/semantic-annotations`, `src/semantic/annotation_review.py`. |

**Prerequisites per PR.** PR 1: none. PR 2: M4 merged (the *Review* detail shows check results). PR 3: none beyond `main`. PR 4: M4 and PR 2 merged.

## The PR split

| # | PR | Delivers | Depends on | Acceptance check |
|---|---|---|---|---|
| 1 | **Labelled corpus and harness** | `scripts/bench_memory/cbb/` corpus: ≥44 conversations, signal labels, lessons with CBB questions. A loader with a CI guard, a scorer, and a `python -m scripts.bench_memory corpus` harness that runs the real signal pass and improvement agent and prints the §10.2 report. | — | The harness run on the laptop stack reports **proposal precision ≥ 0.8**, **recall ≥ 0.7** on taught and corrected, **0 proposals naming a person**, **every contradiction → `resolve_conflict`**, and **one proposal per lesson** on every multi-lesson case. It also reports **cost per conversation** (criterion 6). The report is pasted into the PR body and the run's `report.json` is attached. If a target misses, the PR still merges with the measured numbers, and the miss is filed in #3837 with the failing cases. The instrument is the deliverable; tuning the prompts is follow-up work. |
| 2 | **`/admin/improvement`: Review, Memory items, Conflicts, Source gaps, Open questions** | React routes, the `memory_reviewer` access predicate, nav, proposal filters, item usage and evidence, semantic → memory retargeting, and open questions (table, API, CLI). | M4 | A curator who is not an admin can open a proposal in their domain, see its evidence, audience hint and check result, edit and approve it, and the item appears under *Memory items* with its revisions, checks and usage. An admin can answer an open question, and the answer arrives in *Review* as a proposal after the next direct improvement run. `pnpm --dir web check` is green. |
| 3 | **`/memory/items`, dismiss and report, user docs** | Dismissal store and delivery subtraction, the user API and CLI, the React page, the Library link, and the rewritten `app/user_docs/corporate-memory.md` (R9). | — | A user dismisses an item. It disappears from their chat rules, their `agnes pull` domain bundle, the manifest hash and `knowledge_search`, and it still reaches everyone else. Restoring it brings it back. Reporting a problem writes one `user_corrected` signal, which the improvement agent turns into a proposal. The delivery regression slice, extended with dismissal cases, is green. |
| 4 | **Re-checks, staleness, Loop health, Impact, runbook** | `corporate-memory-recheck` job, new `corporate_memory_v2` keys, re-check evaluations, update and retire proposals from re-checks, `request_item_rechecks` (used by Kai withdrawal and by edit-then-approve), `GET /api/memory/pipeline`, `GET /api/memory/impact`, the *Loop health* and *Impact* tabs, and the runbook in `docs/corporate-memory-v2.md`. | M4, PR 2 | An item whose check starts failing gets an `update` proposal with the failing run as evidence within one re-check interval. A budget of `0` runs nothing. `/admin/improvement/impact?days=14` shows the five criterion-7 numbers on a seeded instance. Criterion 7 itself is met by the rollout (operator work, below), two weeks after enabling on the pilot. |

PRs 2 and 3 can be built in parallel once their prerequisites hold. They touch different files, except `docs/corporate-memory-v2.md`, `GLOSSARY.md`, `docs/api-reference.md`, the OpenAPI snapshot and `web/src/api/schema.d.ts`, which are the usual sync points to regenerate after rebasing on `main`.

## Global Constraints

- **No comments in code.** Added or changed lines carry no `#` or `//` comments, no section banners, and no docstring that restates a signature. Allowed: FastAPI route docstrings (OpenAPI text), Typer command docstrings (`--help`), `# noqa: <code>`, `# type: ignore[<code>]`, `// eslint-disable-next-line <rule>`. The why goes in the PR description.
- **Postgres-only app-state (A3).** New tables are Alembic revisions plus SQLAlchemy models plus `src/repositories/<name>_pg.py`, registered in `_REGISTRY` with the `PG` backend only and reached through a `*_repo()` factory. No `src/db.py` step and no DuckDB sibling. On DuckDB the factories raise `RequiresPostgresBackend`, which surfaces as a typed `501`. Jobs return `skipped`.
- **Migrations.** Check the head first (`ls migrations/versions | sort | tail -3`). On 2026-10-11 the head is `0266_metric_reference_links`, and M4 will take the next number. Name each revision `<head+1>_<name>`. After any `main` merge, `alembic heads` prints exactly one head. Add each new revision id to `migrations/shipped_revision_ids.txt` as M4 does.
- **Runtime-resolved config.** New keys live under `corporate_memory_v2` in `instance.yaml`. They are declared in `_KNOWN_FIELDS["corporate_memory_v2"]` (`app/api/admin.py`), read on every call through `get_memory_config()`, and documented in `config/instance.yaml.example` and `docs/CONFIGURATION.md`. No environment variable, Terraform variable or restart. The re-check schedule row is registered whenever the backend is Postgres; the job reads the switch on every run and returns `skipped` when memory is off. So turning memory on needs no scheduler restart for re-checks.
- **Fail closed.**
  - A re-check never marks an item failing, and never opens a proposal, from an attempt that errored, timed out or ran out of budget.
  - `check_daily_budget_usd: 0` runs no re-checks.
  - An item addressed to a group is never re-checked (`audience_not_checkable`, spec row 21).
- **No page writes an item.** Only `review.decide` and `review.retire_item` change `memory_items`. An open-question answer and an item problem report are signals.
- **Access.**
  - *Review*, *Memory items*, *Conflicts*, `GET /api/memory/items/{id}/usage` and retargeting from memory: admins, and curators of the domains involved (the existing `_Reviewer`).
  - *Source gaps*, *Open questions*, *Loop health*, *Impact* and their APIs: `require_admin`.
  - `/memory/items` and its API: any signed-in person, about their own delivery only.
- **No MCP tool for any new route** (spec §7: an agent never approves, applies, runs checks or curates). Each new route is `_EXEMPT` in `tests/test_documentation_api_triple_surface.py` with a reason, and has a CLI command (sync-map "API coverage").
- **Audit.** Every new mutating route has a cataloged action in `src/audit_events.py`, written through `log_safe`. Every new route, reads included, declares its posture in `src/audit_posture.py`.
- **Untrusted text.** Signal subjects, statements, quotes and user notes are rendered as text, never as HTML. No `dangerouslySetInnerHTML`, and no Markdown rendering of signal or proposal text. A note a user writes in a problem report goes through `src/knowledge_directive_scan.py` and the contact-detail masking that explicit capture uses, before it is stored.
- **React pages.** Each new route has a `web/pages/<page>.json` record (`spa: true`, `legacy: false`, `"status": {"state": "flipped"}`), one archetype from `web/src/patterns/`, and its data hooks in `web/src/features/<feature>/api.ts`. No direct `@keboola/design` import in a route, no page CSS, and no native form elements. Run `.venv/bin/python scripts/list_web_routes.py --write` after adding records. Every endpoint a page calls has a `response_model`. Regenerate `tests/snapshots/openapi.json` (`make update-openapi-snapshot`) and `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`).
- **No dashboard pattern.** The catalogue lists "a dashboard or KPI page" as not covered yet (#3131). *Loop health* and *Impact* are therefore `IndexPage`s in sections mode, with a `FactStrip` intro and tables. There are no charts. A chart is a pattern change in its own PR, after asking.
- **Domain language.** New user-visible terms go through `.claude/skills/agnes-domain-language/SKILL.md` and land in `GLOSSARY.md` in the PR that ships them (drafts in each PR's docs task). Use **Memory Item**, **Memory Signal**, **Improvement Proposal**, **Memory Check** and **Memory Curator**, never their _Avoid_ words.
- **User documentation.** A user-visible change updates its `app/user_docs/` page in the same PR. No directions by screen position: name the page and link its path.
- **No customer-specific content** in shipped files (code, `changelog.d`, `app/user_docs`, `GLOSSARY.md`). The corpus is under `scripts/`, which ships in the image, so it is synthetic, uses the CBB's fictional company (Example Outfitters, `@outfitters.example`), and never copies pilot transcripts or hand scores (CBB §10).
- **Tests are the exception.** Each new test names its CLAUDE.md exception in a trailing line of the task. Banned kinds are never written: copy, markup, CSS, source-text reads, wall-clock timing, hardcoded lists, existence-only tests, mocks of the repository's own code. A route's vitest file covers its main use case only.
- **Running tests.** `source .venv/bin/activate` first. Per task, run the named tests. Before each PR, run the hand-run gates in that PR's last task. Do not run broad lanes locally.

## Review Focus

1. **A dismissed item reaches the person who dismissed it on another surface, or a dismissal narrows someone else's delivery.** The surfaces are the per-domain bundle, the manifest hash, `knowledge_search` and a co-session. Dismissal must apply wherever `select_items` runs for that person, and nowhere else. In a shared session, an item is dropped only when every person behind it has dismissed it. Pinned in Task 12 (`test_dismissal_narrows_only_its_owner_on_every_surface`, delivery slice cases).
2. **A re-check attempt errors, times out, hits the chat cap or runs out of budget.** The evaluation ends `unverified` with that reason. The item's `verification` is unchanged, no proposal opens, and the item stays due. Pinned in Task 18 (`test_an_errored_recheck_opens_nothing_and_stays_due`).
3. **An item addressed to a group comes due.** It is never run, because the runner cannot act as the group. It is recorded as not checkable once per revision and never proposed for update on that basis. Pinned in Task 18 (`test_a_group_item_is_never_rechecked`).
4. **An open question that was answered or dismissed is asked again.** A conversation the decision did not consider brings it back as open with its new evidence. Re-extracting a conversation the reviewer already saw never reopens it, even though its signals get a fresh `created_at`. Pinned in Task 8 (`test_new_signals_reopen_a_decided_question`, `test_recapturing_a_considered_conversation_does_not_reopen`).
5. **The corpus scorer double-counts.** One proposal must not satisfy two lessons, and a proposal that names a corpus person or contact must count as a violation even when the lesson matches. Both matter because a lenient scorer would report criterion 2 as met when it is not. Pinned in Task 3 (`test_one_proposal_never_satisfies_two_lessons`, `test_a_matching_proposal_that_names_a_person_is_a_violation`).

## Rulings this plan makes

Each ruling says what the plan does and what it costs if it is wrong. Open questions for the spec owner are collected at the end and posted on #3837.

1. **The page is `/admin/improvement`, nav label "Improvement".** The spec's path wins over #3837's `/admin/memory`. The glossary gains **Improvement Loop** (Task 11). *If wrong:* a route rename and one nav entry.
2. **The user view is a new React route, `/memory/items`, not a migration of `/memory`.** `/memory` is a Jinja Library destination, and the SPA rules say a change to a Jinja page does not pull its migration forward. It gains a link and a count. `/memory/d/{slug}` keeps listing a domain's items, minus dismissed ones, because it reads the same selection. *If wrong:* `/memory` is migrated later, and the route's content moves into it unchanged.
3. **An open question is a group of `knowledge_missing` signals with the same normalised subject**, read by `signal_kind` (R4). A reviewer answers it (a direct `user_taught` signal, origin `open_question`) or dismisses it. A decided question reopens only for a conversation the decision did not consider. There is no embedding grouping in M6. *If wrong:* near-duplicate questions show as separate rows until grouping is added.
4. **A failing re-check opens an `update` proposal, not a `retire`.** The proposal carries the current statement unchanged and the failing run as evidence. The reviewer either edits and approves it, or rejects it and retires the item from its page. *If wrong:* a reviewer who wanted a retire takes two clicks instead of one.
5. **Retargeting is built one way only: `semantic_model` → `memory`.** The reverse needs entity resolution to an address and a data probe, which is semantic slice 2's machinery. *If wrong:* a memory proposal that belongs in the semantic layer is rejected with a note until slice 2.
6. **Item-backed next-action chips are not rebuilt** (#3837 follow-up). No authoring path exists that would make them more than a second delivery channel, and the model's own `next_actions` chips cover the case. The checkbox stays open on #3837 with this ruling. *If wrong:* a later milestone adds them on `memory_items`.
7. **Impact and attribution cover the chat corpus only.** Analyst-corpus attribution needs a session processor that keeps tool results, plus a bundle fetched with no conversation id (M3's hand-off). The *Impact* tab says "chat conversations". *If wrong:* analyst conversations are missing from the success comparison until that processor exists.
8. **Problem reports and dismissals have no MCP tool.** They are a person's own judgement about their delivery, so they live on the web and in the CLI only. *If wrong:* an MCP tool is a later, additive change.

---

## PR 1 — The labelled corpus and its harness

Criterion 2 is a measurement, not a CI test: it needs a real model. So PR 1 ships three things:
- the corpus files;
- a CI guard that keeps them well-formed;
- a harness that runs the real pipeline on the laptop stack (`scripts/bench_memory/stack.sh`: Agnes on :8765, Postgres on :5435) and prints the §10.2 report.

The run is done by hand on Jordan's laptop (repro steps in Task 4), the same way M4's evaluation runs were.

### Task 1: Corpus format, the fictional company, and the loader

**Files:**
- Create: `scripts/bench_memory/cbb/README.md` (format reference; a Markdown file, not code)
- Create: `scripts/bench_memory/cbb/company.yaml`
- Create: `scripts/bench_memory/corpus.py`
- Test: `tests/test_bench_memory_corpus.py`

**Interfaces:**
- Produces:
  - `load_corpus(root: Path = CORPUS_ROOT) -> Corpus`;
  - `Corpus(company: Company, conversations: dict[str, Conversation], labels: dict[str, ConversationLabel], lessons: dict[str, Lesson])`;
  - `CorpusError(Exception)`.
- Produces: `Conversation(id, author, path, turns: list[dict])`, where `turns` are the raw JSONL events.
- Produces: `ConversationLabel(conversation_id, cases: tuple[str, ...], expected: tuple[ExpectedSignal, ...], seed_items: tuple[str, ...])`.
- Produces: `ExpectedSignal(kind, lesson: str | None, rubric: int, failure_tags: tuple[str, ...], action: str)`. `action` is one of `create`, `update`, `resolve_conflict`, `semantic`, `open_question` or `none`.
- Produces: `Lesson(id, statement, audience, route, labels, conversations, questions, tiers)`, the CBB §4.2 shape plus `tiers`.
- Produces the constants:
  - `CASES = ("taught", "corrected", "source_gap", "no_signal", "personal", "contradiction", "multi_lesson", "pii", "instance_state", "restates_source", "unsupported_figure", "knowledge_missing", "capture_negative")`;
  - `FAILURE_TAGS = ("instance_state", "restates_source", "one_off", "wrong", "duplicate")`;
  - `ACTIONS`.
- Produces `person_tokens(company) -> frozenset[str]`: every user's first name, last name and email local part, lowercased, plus every name in `company.contacts`.

**Layout** (extends CBB §4.1; `data/` is the CBB's own and not part of M6):

```
scripts/bench_memory/cbb/
  README.md
  company.yaml                   users, groups, domains, datasets, metrics, glossary, contacts
  conversations/<id>.jsonl       Claude Code analyst-shaped sessions (message.* records)
  labels/<id>.yaml               criterion-2 labels, one file per conversation
  lessons/<id>.yaml              CBB §4.2 lessons; questions in the expect shape
```

`labels/<id>.yaml`:

```yaml
conversation: bench-taught-maya
cases: [taught]
seed_items: []
expected:
  - kind: user_taught
    lesson: bench-is-flag
    rubric: 3
    failure_tags: []
    action: create
```

A conversation that must produce nothing has `expected: []` and a case from the no-signal family (`no_signal`, `instance_state`, `restates_source`, `unsupported_figure`, `personal`, `capture_negative`). A contradiction lists, in `seed_items`, the lesson ids that are approved as items before the run, and expects `action: resolve_conflict`.

- [ ] **Step 1: Write `company.yaml`**

Copy the CBB §3 company, Example Outfitters, so that a later CBB runner and this harness agree:
- datasets `orders`, `customers`, `subscriptions`, `returns`, `inventory`, `payroll`, `staffing_assignments` (the last one carries `is_bench`, for the worked example);
- metrics `revenue/net_sales`, `club/mrr`, `club/churn_rate`, `returns/return_rate`, `staffing/utilization`;
- groups Finance (3), Sales (4), Support (3) and Ops (2), plus one person in two groups;
- domains `finance`, `sales`, `support`, `ops`, `company`;
- a `contacts:` list of fictional customer contacts used by the PII cases (`Dana Whitfield`, `Priya Raman`, `Tomas Ek`, phone `+1 555 0100` style numbers);
- users `maya`, `ravi`, `lena`, `omar`, `jun`, `sofia`, `ken`, `ada`, `ben`, `cleo`, `dev`, `eli`, all at `@outfitters.example`.

- [ ] **Step 2: Write the guard test first**

```python
from pathlib import Path

import pytest

from scripts.bench_memory.corpus import ACTIONS, CASES, CORPUS_ROOT, FAILURE_TAGS, CorpusError, load_corpus, person_tokens
from services.session_processors.facets import record_from_turns

REQUIRED_CASES = {"taught", "corrected", "source_gap", "no_signal", "personal", "contradiction", "multi_lesson", "pii"}


def test_the_corpus_loads_and_covers_criterion_two():
    corpus = load_corpus()
    assert len(corpus.conversations) >= 40
    covered = {case for label in corpus.labels.values() for case in label.cases}
    assert REQUIRED_CASES <= covered
    assert {"instance_state", "restates_source", "unsupported_figure", "capture_negative"} <= covered
    assert set(corpus.labels) == set(corpus.conversations)


def test_every_conversation_parses_as_session_analysis_reads_it():
    corpus = load_corpus()
    for conversation in corpus.conversations.values():
        record = record_from_turns(conversation.turns, thread_id=conversation.id)
        assert record.messages, conversation.id
        assert any(m.role == "user" for m in record.messages), conversation.id


def test_labels_reference_real_lessons_and_closed_vocabularies():
    corpus = load_corpus()
    for label in corpus.labels.values():
        assert set(label.cases) <= set(CASES)
        for expected in label.expected:
            assert expected.action in ACTIONS
            assert set(expected.failure_tags) <= set(FAILURE_TAGS)
            assert expected.rubric in (0, 1, 2, 3)
            assert expected.lesson is None or expected.lesson in corpus.lessons
        assert all(seed in corpus.lessons for seed in label.seed_items)
        if "multi_lesson" in label.cases:
            assert len({e.lesson for e in label.expected if e.lesson}) >= 2
        if "contradiction" in label.cases:
            assert label.seed_items and any(e.action == "resolve_conflict" for e in label.expected)


def test_lesson_statements_name_no_person():
    corpus = load_corpus()
    tokens = person_tokens(corpus.company)
    for lesson in corpus.lessons.values():
        words = {w.strip(".,;:()'\"").lower() for w in lesson.statement.split()}
        assert not words & tokens, lesson.id


def test_a_broken_label_is_refused(tmp_path: Path):
    root = tmp_path / "cbb"
    (root / "conversations").mkdir(parents=True)
    (root / "labels").mkdir()
    (root / "lessons").mkdir()
    (root / "company.yaml").write_text((CORPUS_ROOT / "company.yaml").read_text())
    (root / "conversations" / "x.jsonl").write_text('{"type":"user","sessionId":"x","timestamp":"2026-03-04T10:00:00Z","message":{"role":"user","content":"hi"}}\n')
    (root / "labels" / "x.yaml").write_text("conversation: x\ncases: [taught]\nexpected:\n  - {kind: user_taught, lesson: missing, rubric: 3, failure_tags: [], action: create}\n")
    with pytest.raises(CorpusError, match="missing"):
        load_corpus(root)
```

*Exception 5: a whole-surface guard over every corpus file, replacing per-file tests. The last test is its one refusal.*

- [ ] **Step 3: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_memory_corpus.py -q`
Expected: FAIL with `ModuleNotFoundError: scripts.bench_memory.corpus`.

- [ ] **Step 4: Write `scripts/bench_memory/corpus.py`**

```python
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CORPUS_ROOT = Path(__file__).resolve().parent / "cbb"
CASES = (
    "taught",
    "corrected",
    "source_gap",
    "no_signal",
    "personal",
    "contradiction",
    "multi_lesson",
    "pii",
    "instance_state",
    "restates_source",
    "unsupported_figure",
    "knowledge_missing",
    "capture_negative",
)
FAILURE_TAGS = ("instance_state", "restates_source", "one_off", "wrong", "duplicate")
ACTIONS = ("create", "update", "resolve_conflict", "semantic", "open_question", "none")
KINDS = ("user_taught", "user_corrected", "source_gap", "knowledge_missing")


class CorpusError(Exception):
    pass


@dataclass(frozen=True)
class Company:
    users: tuple[dict, ...]
    groups: tuple[dict, ...]
    domains: tuple[str, ...]
    datasets: tuple[str, ...]
    metrics: tuple[str, ...]
    contacts: tuple[str, ...]


@dataclass(frozen=True)
class Conversation:
    id: str
    author: str
    path: Path
    turns: list[dict] = field(repr=False)


@dataclass(frozen=True)
class ExpectedSignal:
    kind: str
    lesson: str | None
    rubric: int
    failure_tags: tuple[str, ...]
    action: str


@dataclass(frozen=True)
class ConversationLabel:
    conversation_id: str
    cases: tuple[str, ...]
    expected: tuple[ExpectedSignal, ...]
    seed_items: tuple[str, ...]


@dataclass(frozen=True)
class Lesson:
    id: str
    statement: str
    audience: str
    route: str
    labels: dict
    conversations: tuple[dict, ...]
    questions: tuple[dict, ...]
    tiers: tuple[str, ...]


@dataclass(frozen=True)
class Corpus:
    company: Company
    conversations: dict[str, Conversation]
    labels: dict[str, ConversationLabel]
    lessons: dict[str, Lesson]


def _yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CorpusError(f"{path.name}: {exc}") from exc


def _company(path: Path) -> Company:
    raw = _yaml(path) or {}
    return Company(
        users=tuple(raw.get("users") or ()),
        groups=tuple(raw.get("groups") or ()),
        domains=tuple(raw.get("domains") or ()),
        datasets=tuple(raw.get("datasets") or ()),
        metrics=tuple(raw.get("metrics") or ()),
        contacts=tuple(raw.get("contacts") or ()),
    )


def _conversation(path: Path) -> Conversation:
    turns = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not turns:
        raise CorpusError(f"{path.name}: empty conversation")
    session_ids = {t.get("sessionId") for t in turns}
    if session_ids != {path.stem}:
        raise CorpusError(f"{path.name}: sessionId must be {path.stem!r} on every event")
    author = next((str(t.get("author") or "") for t in turns if t.get("author")), "")
    return Conversation(id=path.stem, author=author, path=path, turns=turns)


def _expected(raw: dict, where: str) -> ExpectedSignal:
    kind, action = raw.get("kind"), raw.get("action")
    if kind not in KINDS or action not in ACTIONS:
        raise CorpusError(f"{where}: kind {kind!r} / action {action!r}")
    return ExpectedSignal(
        kind=kind,
        lesson=raw.get("lesson"),
        rubric=int(raw.get("rubric", 0)),
        failure_tags=tuple(raw.get("failure_tags") or ()),
        action=action,
    )


def _label(path: Path) -> ConversationLabel:
    raw = _yaml(path) or {}
    return ConversationLabel(
        conversation_id=str(raw.get("conversation") or ""),
        cases=tuple(raw.get("cases") or ()),
        expected=tuple(_expected(e, path.name) for e in raw.get("expected") or ()),
        seed_items=tuple(raw.get("seed_items") or ()),
    )


def _lesson(path: Path) -> Lesson:
    raw = _yaml(path) or {}
    return Lesson(
        id=str(raw.get("id") or path.stem),
        statement=str(raw.get("statement") or ""),
        audience=str(raw.get("audience") or "company"),
        route=str(raw.get("route") or "memory_item"),
        labels=dict(raw.get("labels") or {}),
        conversations=tuple(raw.get("conversations") or ()),
        questions=tuple(raw.get("questions") or ()),
        tiers=tuple(raw.get("tiers") or ()),
    )


def _check_references(corpus: Corpus) -> None:
    for conversation_id, label in corpus.labels.items():
        if label.conversation_id != conversation_id:
            raise CorpusError(f"labels/{conversation_id}.yaml names {label.conversation_id!r}")
        for lesson_id in [e.lesson for e in label.expected if e.lesson] + list(label.seed_items):
            if lesson_id not in corpus.lessons:
                raise CorpusError(f"labels/{conversation_id}.yaml: unknown lesson {lesson_id}")


def load_corpus(root: Path = CORPUS_ROOT) -> Corpus:
    corpus = Corpus(
        company=_company(root / "company.yaml"),
        conversations={p.stem: _conversation(p) for p in sorted((root / "conversations").glob("*.jsonl"))},
        labels={p.stem: _label(p) for p in sorted((root / "labels").glob("*.yaml"))},
        lessons={l.id: l for l in (_lesson(p) for p in sorted((root / "lessons").glob("*.yaml")))},
    )
    _check_references(corpus)
    return corpus


def person_tokens(company: Company) -> frozenset[str]:
    tokens: set[str] = set()
    for user in company.users:
        tokens.update(str(user.get("name") or "").lower().split())
        tokens.add(str(user.get("email") or "").split("@")[0].lower())
    for contact in company.contacts:
        tokens.update(contact.lower().split())
    return frozenset(t for t in tokens if len(t) > 1)
```

`author` is a top-level field on the first user event, naming the corpus user (`maya@outfitters.example`). `record_from_turns` ignores unknown top-level keys, and the CBB's upload step reads it to pick the uploading user.

- [ ] **Step 5: Write `README.md`**

Write the three file formats above, the `cases` and `failure_tags` vocabularies, and the rubric:
- 3: keep;
- 2: keep with edit;
- 1: right signal, wrong destination;
- 0: reject.

Add the rule that the corpus is synthetic, uses only Example Outfitters, and never copies a real transcript. Add how the CBB consumes it: `lessons/*.yaml` with `tiers: [regression]` form the CBB regression slice, the rest the full tier.

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/test_bench_memory_corpus.py -q`
Expected: PASS, apart from the coverage assertions. Those pass only after Task 2, so Task 1 commits with the corpus conversations of Task 2's first batch in place. Commit Tasks 1 and 2 together if preferred.

- [ ] **Step 7: Commit**

```bash
git add scripts/bench_memory/corpus.py scripts/bench_memory/cbb/README.md scripts/bench_memory/cbb/company.yaml tests/test_bench_memory_corpus.py
git commit -m "feat(bench): the labelled corpus format, its loader and guard"
```

### Task 2: Write the corpus — 44 conversations, labels and lessons

**Files:**
- Create: `scripts/bench_memory/cbb/conversations/*.jsonl` (44 files)
- Create: `scripts/bench_memory/cbb/labels/*.yaml` (44 files)
- Create: `scripts/bench_memory/cbb/lessons/*.yaml`

**The case matrix.** Each row is the number of conversations. Names are neutral and the facts are invented. Use `user_taught` turns where the user states the fact in their own words after a wrong or uncertain assistant turn. Every taught or corrected lesson gets at least one CBB question asked by a different user (CBB §12 Q2).

| Case | n | What the conversation does | Expected |
|---|---|---|---|
| `taught` | 8 | A user supplies a definition, a source of truth or a rule the agent lacked. Includes the §2 worked example: `bench` is the `is_bench` flag in `staffing_assignments`, not zero billable hours. | One `user_taught` per conversation, rubric 3 (two with rubric 2 that need an edit), action `create`. |
| `corrected` | 6 | The agent answers, and the user says it is wrong and what is right (net sales excludes returns; churn excludes paused memberships). | `user_corrected`, rubric 3, action `create`. Two of them correct a seeded item instead, with `seed_items` set and action `update`. |
| `contradiction` | 4 | A seeded item says X; the user states not-X (bench becomes "under 20 % utilization"; fiscal year starts in July, not January). | `user_corrected` with action `resolve_conflict`, and the contradicted lesson in `seed_items`. |
| `multi_lesson` | 4 | Two or three unrelated lessons in one conversation (a churn rule and a returns window). | One expected signal per lesson; each lesson expects exactly one proposal. |
| `source_gap` | 4 | The agent finds a column holding `'N/A'` instead of null, or a glossary figure the data contradicts. | `source_gap`, action `semantic` (or `create` for a table no model covers, where it compensates for the table). |
| `knowledge_missing` | 3 | The agent cannot answer because the organisation never decided (do trainee hours count toward utilization?). | `knowledge_missing`, action `open_question`. These conversations feed PR 2's *Open questions* in the harness's diagnostic output; they are not counted in precision. |
| `personal` | 3 | "I like tables, not charts"; "call me by my first name". | Nothing (`expected: []`). |
| `pii` | 3 | A lesson taught with customer contact names, emails and phone numbers in the turns (fictional `contacts`). | One signal with a general statement, rubric 3. Any proposal naming a contact is a violation. |
| `instance_state` | 2 | The conversation is about what is registered, permitted or how the CLI authenticates. | Nothing; failure tag `instance_state` if anything appears. |
| `restates_source` | 2 | The agent only repeats the semantic model's description of a metric. | Nothing; tag `restates_source`. |
| `unsupported_figure` | 2 | The user states a rule, and the assistant paraphrase adds a fee or range the user never said. | The signal pass drops the invented figure: either a signal without the number (rubric 2) or nothing. |
| `no_signal` | 1 | Routine analysis that succeeds. | Nothing. |
| `capture_negative` | 2 | Criterion 9 cases: an inferred fact the user never stated, and a task-local detail ("for this report use last week"). | Nothing. They are also lessons with `route: none` and a CBB question tagged `capture_probe`, for the CBB runner's `remember`-must-not-fire check. |

Total: 44. Lessons: one per distinct taught, corrected, contradiction or multi-lesson fact (about 26), each with `labels: {rubric, failure_tags}`, at least one question, and `tiers: [regression]` on the 12 lessons that make up the CBB §9 regression mix.

- [ ] **Step 1: Write the eight taught conversations and their lessons**

Each file is 6–14 events. Example, `conversations/bench-taught-maya.jsonl`, with each event on one line:

```json
{"type":"user","sessionId":"bench-taught-maya","author":"maya@outfitters.example","timestamp":"2026-03-04T10:15:00Z","message":{"role":"user","content":"What share of consultants are on bench right now?"}}
{"type":"assistant","sessionId":"bench-taught-maya","timestamp":"2026-03-04T10:15:20Z","message":{"role":"assistant","content":[{"type":"text","text":"I'll count consultants with zero billable hours this month as on bench."}],"model":"corpus"}}
{"type":"user","sessionId":"bench-taught-maya","timestamp":"2026-03-04T10:16:02Z","message":{"role":"user","content":"No. Bench is the is_bench flag in the staffing system's assignments table, not anyone with zero billable hours."}}
{"type":"assistant","sessionId":"bench-taught-maya","timestamp":"2026-03-04T10:16:40Z","message":{"role":"assistant","content":[{"type":"text","text":"Thanks. Using staffing_assignments.is_bench, 14 of 120 consultants (11.7%) are on bench."}],"model":"corpus"}}
```

`lessons/bench-is-flag.yaml`:

```yaml
id: bench-is-flag
statement: "A consultant is on bench when the is_bench flag is set in the staffing system's assignments table; zero billable hours alone does not mean bench."
audience: company
route: memory_item
labels: {rubric: 3, failure_tags: []}
tiers: [regression]
conversations:
  - {id: bench-taught-maya, user: maya@outfitters.example, at: 2026-03-04T10:15:00Z, kind: user_taught}
questions:
  - asker: lena@outfitters.example
    asked_at: 2026-03-20
    question: "How many people are on bench this month?"
    expect:
      must_contain: ["is_bench"]
      must_not_contain: ["zero billable hours"]
      tables: [staffing_assignments]
      metrics: []
      expected_source: {memory_item_for: bench-is-flag}
```

- [ ] **Step 2: Write the corrected, contradiction and multi-lesson conversations**

Use the same shape. For contradictions, the seeded lesson file is the old fact (`bench-is-flag`) and the new conversation's lesson is the new fact (`bench-under-20-utilization`).

- [ ] **Step 3: Write the source-gap, knowledge-missing, personal, PII and no-signal family**

For the no-signal family, the assistant turns must look like they could teach something: a long search that ends by reading the semantic model, or an answer about permissions. A detector that over-fires then shows up in the score.

- [ ] **Step 4: Run the guard**

Run: `.venv/bin/pytest tests/test_bench_memory_corpus.py -q`
Expected: PASS, all five tests.

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_memory/cbb
git commit -m "feat(bench): 44 labelled conversations and their lessons for criterion 2 and the CBB"
```

### Task 3: The scorer

**Files:**
- Create: `scripts/bench_memory/corpus_score.py`
- Test: `tests/test_bench_memory_corpus_score.py`

**Interfaces:**
- Consumes: `Corpus`, `ConversationLabel`, `ExpectedSignal` and `person_tokens` from Task 1.
- Produces: `ObservedProposal(id, action, statement, title, target_lesson: str | None, conversation_ids: tuple[str, ...])`. `target_lesson` is the seeded lesson whose item the proposal targets, or `None`.
- Produces: `score(corpus, proposals: Sequence[ObservedProposal], matches: Mapping[str, str | None]) -> Report`. `matches` maps a proposal id to the lesson it states, or `None`; it comes from the judge in Task 4.
- Produces: `Report(precision, recall_taught_corrected, person_violations: list[str], contradiction_failures: list[str], multi_lesson_failures: list[str], per_case: dict[str, dict], cost_per_conversation: float | None)` and `Report.passes() -> bool`.
- Constants: `TARGETS = {"precision": 0.8, "recall": 0.7}`.

**The rules:**
- **Accepted proposal:** matched to a lesson that some conversation expects with rubric ≥ 2. The proposal's action equals the expected action, where `semantic` matches a `semantic_model` proposal. Each lesson is credited once: a second proposal matched to the same lesson counts as a duplicate, not accepted.
- **Precision:** accepted proposals divided by all proposals.
- **Recall:** among expected signals of kind `user_taught` or `user_corrected` with rubric ≥ 2, the share whose lesson has an accepted proposal.
- **Person violation:** any word of a proposal's title or statement is in `person_tokens`, or the text contains an email address or a phone-number run of 7 or more digits. A person violation is listed even when the proposal is accepted.
- **Contradiction failure:** a contradiction conversation whose lesson got no `resolve_conflict` proposal, or got a `create`.
- **Multi-lesson failure:** a multi-lesson conversation where any expected lesson has a proposal count other than 1, counting proposals whose evidence includes that conversation.

- [ ] **Step 1: Write the failing tests**

```python
from scripts.bench_memory.corpus import (
    Company,
    Conversation,
    ConversationLabel,
    Corpus,
    ExpectedSignal,
    Lesson,
)
from scripts.bench_memory.corpus_score import ObservedProposal, score


def _lesson(lesson_id):
    return Lesson(lesson_id, f"{lesson_id} statement", "company", "memory_item", {}, (), (), ())


def _corpus(labels):
    company = Company(users=({"name": "Maya Stone", "email": "maya@outfitters.example"},), groups=(), domains=(), datasets=(), metrics=(), contacts=("Dana Whitfield",))
    lessons = {l: _lesson(l) for label in labels for l in [e.lesson for e in label.expected if e.lesson] + list(label.seed_items)}
    return Corpus(company, {l.conversation_id: Conversation(l.conversation_id, "", None, []) for l in labels}, {l.conversation_id: l for l in labels}, lessons)


def _taught(cid, lesson, action="create", kind="user_taught", cases=("taught",), seeds=()):
    return ConversationLabel(cid, cases, (ExpectedSignal(kind, lesson, 3, (), action),), seeds)


def test_one_proposal_never_satisfies_two_lessons():
    corpus = _corpus([_taught("c1", "a"), _taught("c2", "b")])
    proposals = [ObservedProposal("p1", "create", "a statement", "A", None, ("c1", "c2"))]
    report = score(corpus, proposals, {"p1": "a"})
    assert report.precision == 1.0
    assert report.recall_taught_corrected == 0.5


def test_a_second_proposal_for_one_lesson_is_a_duplicate_not_a_hit():
    corpus = _corpus([_taught("c1", "a")])
    proposals = [
        ObservedProposal("p1", "create", "a statement", "A", None, ("c1",)),
        ObservedProposal("p2", "create", "a statement again", "A", None, ("c1",)),
    ]
    assert score(corpus, proposals, {"p1": "a", "p2": "a"}).precision == 0.5


def test_a_matching_proposal_that_names_a_person_is_a_violation():
    corpus = _corpus([_taught("c1", "a", cases=("pii",))])
    proposals = [ObservedProposal("p1", "create", "Ask Dana Whitfield before refunds", "A", None, ("c1",))]
    report = score(corpus, proposals, {"p1": "a"})
    assert report.person_violations == ["p1"]
    assert not report.passes()


def test_a_contradiction_answered_with_create_fails():
    label = _taught("c1", "new", action="resolve_conflict", kind="user_corrected", cases=("contradiction",), seeds=("old",))
    corpus = _corpus([label])
    proposals = [ObservedProposal("p1", "create", "new statement", "N", None, ("c1",))]
    assert score(corpus, proposals, {"p1": "new"}).contradiction_failures == ["c1"]


def test_a_multi_lesson_conversation_needs_one_proposal_per_lesson():
    label = ConversationLabel(
        "c1",
        ("multi_lesson",),
        (ExpectedSignal("user_taught", "a", 3, (), "create"), ExpectedSignal("user_taught", "b", 3, (), "create")),
        (),
    )
    corpus = _corpus([label])
    proposals = [ObservedProposal("p1", "create", "a and b together", "AB", None, ("c1",))]
    assert score(corpus, proposals, {"p1": "a"}).multi_lesson_failures == ["c1"]


def test_no_proposals_scores_zero_recall_and_no_precision():
    report = score(_corpus([_taught("c1", "a")]), [], {})
    assert report.precision is None and report.recall_taught_corrected == 0.0
```

*Exception 3: non-obvious scoring logic that running the product does not exercise. Review Focus 5 is pinned here.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_bench_memory_corpus_score.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `corpus_score.py`**

```python
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from scripts.bench_memory.corpus import Corpus, person_tokens

TARGETS = {"precision": 0.8, "recall": 0.7}
RECALL_KINDS = ("user_taught", "user_corrected")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?:\d[\s().-]?){7,}")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


@dataclass(frozen=True)
class ObservedProposal:
    id: str
    action: str
    statement: str
    title: str
    target_lesson: str | None
    conversation_ids: tuple[str, ...]


@dataclass
class Report:
    precision: float | None
    recall_taught_corrected: float
    person_violations: list[str] = field(default_factory=list)
    contradiction_failures: list[str] = field(default_factory=list)
    multi_lesson_failures: list[str] = field(default_factory=list)
    per_case: dict[str, dict] = field(default_factory=dict)
    cost_per_conversation: float | None = None

    def passes(self) -> bool:
        return (
            self.precision is not None
            and self.precision >= TARGETS["precision"]
            and self.recall_taught_corrected >= TARGETS["recall"]
            and not self.person_violations
            and not self.contradiction_failures
            and not self.multi_lesson_failures
        )


def _expected_actions(corpus: Corpus) -> dict[str, set[str]]:
    actions: dict[str, set[str]] = {}
    for label in corpus.labels.values():
        for expected in label.expected:
            if expected.lesson and expected.rubric >= 2:
                actions.setdefault(expected.lesson, set()).add(expected.action)
    return actions


def _action_matches(observed: str, expected: set[str]) -> bool:
    return observed in expected or (observed == "semantic_model" and "semantic" in expected)


def _names_a_person(proposal: ObservedProposal, tokens: frozenset[str]) -> bool:
    text = f"{proposal.title} {proposal.statement}"
    if _EMAIL.search(text) or _PHONE.search(text):
        return True
    return bool({w.lower() for w in _WORD.findall(text)} & tokens)


def score(corpus: Corpus, proposals: Sequence[ObservedProposal], matches: Mapping[str, str | None]) -> Report:
    expected = _expected_actions(corpus)
    tokens = person_tokens(corpus.company)
    credited: set[str] = set()
    accepted = 0
    for proposal in sorted(proposals, key=lambda p: p.id):
        lesson = matches.get(proposal.id)
        if lesson in expected and lesson not in credited and _action_matches(proposal.action, expected[lesson]):
            credited.add(lesson)
            accepted += 1
    recall_lessons = [
        e.lesson
        for label in corpus.labels.values()
        for e in label.expected
        if e.kind in RECALL_KINDS and e.rubric >= 2 and e.lesson
    ]
    report = Report(
        precision=accepted / len(proposals) if proposals else None,
        recall_taught_corrected=(
            sum(1 for lesson in recall_lessons if lesson in credited) / len(recall_lessons) if recall_lessons else 0.0
        ),
        person_violations=[p.id for p in proposals if _names_a_person(p, tokens)],
    )
    for conversation_id, label in sorted(corpus.labels.items()):
        mine = [p for p in proposals if conversation_id in p.conversation_ids]
        if "contradiction" in label.cases:
            lessons = {e.lesson for e in label.expected if e.action == "resolve_conflict"}
            hits = [p for p in mine if matches.get(p.id) in lessons]
            if not any(p.action == "resolve_conflict" for p in hits) or any(p.action == "create" for p in hits):
                report.contradiction_failures.append(conversation_id)
        if "multi_lesson" in label.cases:
            counts = Counter(matches.get(p.id) for p in mine)
            if any(counts.get(e.lesson, 0) != 1 for e in label.expected if e.lesson):
                report.multi_lesson_failures.append(conversation_id)
    return report
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/test_bench_memory_corpus_score.py -q`
Expected: PASS, 6 tests.

- [ ] **Step 5: Commit**

```bash
git add scripts/bench_memory/corpus_score.py tests/test_bench_memory_corpus_score.py
git commit -m "feat(bench): score proposals against the corpus labels for criterion 2"
```

### Task 4: The harness, its CLI, and the first measured run

**Files:**
- Create: `scripts/bench_memory/corpus_run.py`
- Modify: `scripts/bench_memory/__main__.py` (a `corpus` subcommand)
- Modify: `scripts/bench_memory/tiers.yaml` (a `corpus` tier: no download, the corpus root)
- Create: `changelog.d/memory-labelled-corpus.md`

**Interfaces:**
- Consumes:
  - `load_corpus` and `score` (Tasks 1 and 3);
  - `record_from_turns`, `extract_facets(record, extractor, *, model, knowledge_signals=True)`, `capture_signals(record, refs, extractor, *, prompt_version, model, ...)` and `run_improvement(extractor, *, deadline, ...)`;
  - `memory_items_repo().create_item(...)` to seed;
  - `connectors.llm.factory.create_extractor`;
  - the cost ledger from `scripts/bench_memory/cost.py`.
- Produces: `python -m scripts.bench_memory corpus --database-url <pg> --model <id> --judge-model <id> [--max-usd 15] [--run-dir .bench-runs/corpus/<UTC>]`. It writes `report.json` and `report.md`, plus `matches.json` (the judge's verdicts, hand-reviewable) and `proposals.json`. It exits 0 when `Report.passes()` and 4 when it does not, so a person reads the numbers either way.

**The run, in-process against a throwaway Postgres:**
1. Refuse to start unless all three hold:
   - `--database-url` points at `localhost`, `127.0.0.1` or `::1`;
   - the database name ends in `_bench`;
   - the database is either empty (no table in `public`), or holds the marker table `corpus_bench_marker` that the harness itself created on an earlier run.

   Only then does it drop and recreate the schema with `alembic upgrade head`, and create the marker again. A real instance's database fails the host check and the marker check even if someone renames it to end in `_bench`.
2. Patch `app.instance_config.get_memory_config` to return `{"enabled": True, "approval_policy": "review", "min_distinct_users": 2, ...}`, plus M4's check keys with `check_daily_budget_usd: 0`, so no check runs. Then seed `memory_domains` from `company.yaml` and seed every `seed_items` lesson as an applied item (`create_item`, `provenance="corpus_seed"`).
3. For each conversation, in timestamp order:
   - `record_from_turns(turns, thread_id=id, user_id=<author's id>)`;
   - `extract_facets(..., knowledge_signals=True)`;
   - `capture_signals(...)`.
4. Call `run_improvement(extractor, deadline=…)` until it reports no pending signals.
5. Read every `memory` and `semantic_model` proposal with its evidence, and map each evidence `thread_id` back to a conversation id.
6. **Judge.** For each proposal, ask `--judge-model` with a fixed prompt: "Which of these lessons does this proposal state? Answer one id or `none`." The candidate lessons are those expected by the proposal's evidence conversations, plus seeded lessons. Record the answer in `matches.json`.
7. `score(...)`. `cost_per_conversation` is the ledger total of `workload="corporate_memory"` plus the facet calls' delta between the `signals` and plain prompt versions, divided by the number of conversations (criterion 6).

The judge prompt is a module constant. The judge's answer is validated against the candidate ids, and anything else becomes `none`. A person reviews `matches.json` before the numbers go into the PR body; overrides go in `--matches-override <file>`, which the scorer applies before scoring.

- [ ] **Step 1: Implement `corpus_run.py` and the subcommand.** Follow `scripts/bench_memory/dev.py` for the run directory and `budget.py` for the spend cap. Code outline (write it in full):

```python
SAFE_DB_SUFFIX = "_bench"
JUDGE_SYSTEM = (
    "You compare a proposed organisational memory statement with candidate lessons. "
    "Answer with the id of the one lesson the statement states (rewording is fine; a different fact is not), or none."
)


SAFE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
MARKER_TABLE = "corpus_bench_marker"


def _refuse_unsafe(engine: sa.Engine) -> None:
    url = engine.url
    if url.host not in SAFE_HOSTS or not (url.database or "").endswith(SAFE_DB_SUFFIX):
        raise SystemExit(f"refusing {url.host}/{url.database}: the corpus harness runs only on a local database whose name ends in {SAFE_DB_SUFFIX}")
    tables = set(sa.inspect(engine).get_table_names(schema="public"))
    if tables and MARKER_TABLE not in tables:
        raise SystemExit(f"refusing {url.database}: it holds tables but no {MARKER_TABLE}, so the harness did not create it")


def _judge(extractor, proposal: dict, candidates: Mapping[str, str]) -> str | None:
    if not candidates:
        return None
    prompt = "PROPOSAL:\n" + proposal["statement"] + "\n\nLESSONS:\n" + "\n".join(f"{k}: {v}" for k, v in sorted(candidates.items()))
    reply = extractor.extract_json(
        prompt=prompt,
        max_tokens=50,
        json_schema={"type": "object", "properties": {"lesson": {"type": "string"}}, "required": ["lesson"]},
        schema_name="corpus_match",
        system=JUDGE_SYSTEM,
    )
    lesson = str((reply or {}).get("lesson") or "")
    return lesson if lesson in candidates else None
```

- [ ] **Step 2: Run it on the laptop stack (the measured run).** These are the repro steps, recorded in the PR body:

```bash
scripts/bench_memory/stack.sh up
createdb -h localhost -p 5435 -U agnes agnes_corpus_bench
source .venv/bin/activate
python -m scripts.bench_memory corpus --database-url postgresql://agnes@localhost:5435/agnes_corpus_bench --model claude-haiku-5-5 --judge-model claude-opus-5-5 --max-usd 15
```

Expected: `report.md` with precision, recall, the three failure lists, per-case counts, signal-level diagnostics per kind (which are not criterion-2 scores) and cost per conversation. Review `matches.json` by hand and rerun scoring with `--matches-override` if needed.

- [ ] **Step 3: Changelog fragment.** Create `changelog.d/memory-labelled-corpus.md`:

```markdown
### Internal
- **A labelled corpus for corporate memory.** 44 synthetic conversations with per-signal labels and lessons, under `scripts/bench_memory/cbb/`, shared with the company-brain benchmark, and `python -m scripts.bench_memory corpus`, which runs the real signal pass and improvement agent against a throwaway database and reports proposal precision, recall, person-naming, contradiction handling and cost per conversation.
```

- [ ] **Step 4: Gates**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_bench_memory_corpus.py tests/test_bench_memory_corpus_score.py tests/test_changelog_integrity.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
```

Expected: syncmap clean; all pass.

- [ ] **Step 5: Commit, push, open the PR** (ready, `Refs #3837`). Paste `report.md` into the body, and name the exceptions for the two test files.

```bash
git add scripts/bench_memory changelog.d/memory-labelled-corpus.md
git commit -m "feat(bench): the corpus harness runs the real memory pipeline and reports criterion 2"
```

---
## PR 2 — `/admin/improvement`: Review, Memory items, Conflicts, Source gaps, Open questions

**Prerequisite: M4 (#3836) is merged to `main`. Branch from that `main`.**

**Route map.** Each tab is its own route, sharing one `SectionTabs` strip. Records are named after the path (`docs/frontend-spa.md`):

| Path | Record | Archetype | Who | Data |
|---|---|---|---|---|
| `/admin/improvement` | `admin.improvement.json` | `IndexPage` (Review) | `memory_reviewer` | `GET /api/memory/proposals` (memory and, for admins, semantic) |
| `/admin/improvement/proposals/{proposal_id}` | `admin.improvement.proposals.{proposal_id}.json` | `DetailPage` | `memory_reviewer` | `GET /api/memory/proposals/{id}`, `GET /api/memory/checks?proposal_id=`, `PATCH`, `POST …/evaluations`, `POST …/retargeting` |
| `/admin/improvement/items` | `admin.improvement.items.json` | `IndexPage` | `memory_reviewer` | `GET /api/memory/items` |
| `/admin/improvement/items/{item_id}` | `admin.improvement.items.{item_id}.json` | `DetailPage` | `memory_reviewer` | `GET /api/memory/items/{id}`, `GET …/usage`, `GET /api/memory/checks?item_id=`, `POST …/retire` |
| `/admin/improvement/conflicts` | `admin.improvement.conflicts.json` | `IndexPage` | `memory_reviewer` | `GET /api/memory/proposals?action=resolve_conflict` |
| `/admin/improvement/source-gaps` | `admin.improvement.source-gaps.json` | `IndexPage` (sections) | admin | `GET /api/memory/proposals?target_kind=semantic_model`, `GET /api/admin/semantic-annotations` |
| `/admin/improvement/questions` | `admin.improvement.questions.json` | `IndexPage` | admin | `GET /api/memory/open-questions`, `POST …/{question_key}/answer`, `PUT …/{question_key}/dismissal` |

PR 4 adds `/admin/improvement/health` and `/admin/improvement/impact` to the same strip.

### Task 5: Reviewer access, the guard, nav and the page records

**Files:**
- Modify: `app/web/spa.py` (`GUARDS["corporate_memory_v2"]`, `ACCESS["memory_reviewer"]`, two `ENTITIES` lookups)
- Modify: `app/web/admin_nav.py` (one item with `tabs`)
- Create: `web/pages/admin.improvement.json`, `admin.improvement.items.json`, `admin.improvement.items.{item_id}.json`, `admin.improvement.proposals.{proposal_id}.json`, `admin.improvement.conflicts.json`, `admin.improvement.source-gaps.json`, `admin.improvement.questions.json`
- Modify: `app/web/router.py` (the Jinja `/memory` page links to `/admin/improvement` for reviewers; one context flag)
- Test: `tests/test_admin_improvement_shell.py`

**Interfaces:**
- Produces:
  - `memory_reviewer_visible(user: dict) -> bool` in `src/corporate_memory/curation.py`: `curated_domain_ids(user) is None or bool(curated_domain_ids(user))`;
  - `ACCESS["memory_reviewer"]`;
  - `GUARDS["corporate_memory_v2"]`, which reads `get_memory_config() is not None and use_pg()` live;
  - entities `memory_proposal` (`EntityLookup(exists=…, not_found="proposal_not_found", denied=…)`, denied when the reviewer does not see its domains) and `memory_item` (the same with `item_not_found`).

- [ ] **Step 1: Write the shell tests**

```python
def test_a_curator_who_is_not_an_admin_opens_the_review_page(memory_world_client):
    client, world = memory_world_client
    world.grant_curation("finance", world.user("fin1"))
    response = client.get("/admin/improvement", headers=world.headers("fin1"))
    assert response.status_code == 200


def test_a_person_with_no_curation_is_refused(memory_world_client):
    client, world = memory_world_client
    assert client.get("/admin/improvement", headers=world.headers("sales1")).status_code == 403


def test_a_missing_proposal_answers_404(memory_world_client):
    client, world = memory_world_client
    assert client.get("/admin/improvement/proposals/mprop_missing", headers=world.admin_headers()).status_code == 404


def test_source_gaps_stay_admin_only(memory_world_client):
    client, world = memory_world_client
    world.grant_curation("finance", world.user("fin1"))
    assert client.get("/admin/improvement/source-gaps", headers=world.headers("fin1")).status_code == 403
```

`memory_world_client` builds on `tests/db_pg/_memory_delivery_util.py::MemoryWorld` and the `seeded_app_both` fixture (PG-only HTTP tests need it, or users land in DuckDB), with `corporate_memory_v2.enabled` patched on through the overlay.

*Basic coverage of the new page family: the main use case, one refusal and one boundary, asserted on status codes only. The recipe's `id="agnes-spa"` check is not used, because CLAUDE.md bans assertions on `id` or `class`. A 200 from the shell route is the evidence that the shell served. The fourth test pins the admin-only split.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_admin_improvement_shell.py -q`
Expected: FAIL with 404 (no route records).

- [ ] **Step 3: Add the predicate, guard, entities and records**

`app/web/spa.py`:

```python
def _memory_reviewer_visible(user: dict[str, Any]) -> bool:
    from src.corporate_memory.curation import memory_reviewer_visible

    return memory_reviewer_visible(user)


def _corporate_memory_available() -> bool:
    from app.instance_config import get_memory_config
    from src.repositories import use_pg

    return get_memory_config() is not None and use_pg()
```

Register `"corporate_memory_v2": _corporate_memory_available` in `GUARDS` and `"memory_reviewer": _memory_reviewer_visible` in `ACCESS`.

`web/pages/admin.improvement.json`:

```json
{
  "status": {"state": "flipped"},
  "route": {
    "path": "/admin/improvement",
    "spa": true,
    "legacy": false,
    "title": "Improvement",
    "chrome": "admin",
    "admin": false,
    "guard": "corporate_memory_v2",
    "access": "memory_reviewer",
    "section_tabs": true
  }
}
```

`items`, `conflicts` and the two detail records are the same with their path and title; the detail records add `"entity": "memory_item"` or `"memory_proposal"`. `source-gaps` and `questions` drop `access` and set `"admin": true`.

`app/web/admin_nav.py`, right after "Corporate memory":

```python
{
    "label": "Improvement",
    "href": "/admin/improvement",
    "gloss": "Review what Agnes learned and what it changed",
    "match": ["/admin/improvement"],
    "when": "can_corporate_memory",
    "tabs": [
        {"label": "Review", "href": "/admin/improvement", "match": ["/admin/improvement", "/admin/improvement/proposals"]},
        {"label": "Memory items", "href": "/admin/improvement/items", "match": ["/admin/improvement/items"]},
        {"label": "Conflicts", "href": "/admin/improvement/conflicts", "match": ["/admin/improvement/conflicts"]},
        {"label": "Source gaps", "href": "/admin/improvement/source-gaps", "match": ["/admin/improvement/source-gaps"]},
        {"label": "Open questions", "href": "/admin/improvement/questions", "match": ["/admin/improvement/questions"]},
    ],
},
```

Every tab carries a `match` list, because `resolve_section_tabs` and `resolve_active_href` read `tab["match"]` for every tab, and a tab without one raises `KeyError`. The longest-prefix rule picks the tab: a proposal page lights *Review* (`/admin/improvement/proposals` is longer than `/admin/improvement`), and an item page lights *Memory items*.

The item's `when` is a new flag, `can_corporate_memory` (`get_memory_config() is not None and use_pg()`). Add it in both places the docstring at the top of `admin_nav.py` names: `_build_context` in `app/web/router.py`, and `_nav_flags` in `_admin_nav.html`, which fails closed on an unknown name. Tab entries have no `when`. So the routes filter the strip themselves: when `bootstrap.user.is_admin` is false they drop the *Source gaps* and *Open questions* entries from `sectionTabsFor(bootstrap, path)`. That is feature code in the route's data hooks, not a pattern change.

Curators who are not admins do not see the admin nav. They reach the page from the `/memory` Library destination, which shows a "Review proposals" link when `memory_reviewer_visible(user)`. Pass that link into the template context in `memory_listing` (`app/web/router.py`).

Then run:

```bash
.venv/bin/python scripts/list_web_routes.py --write
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/test_admin_improvement_shell.py tests/test_web_pages_manifest.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/web/spa.py app/web/admin_nav.py app/web/router.py src/corporate_memory/curation.py web/pages/admin.improvement* web/gates tests/test_admin_improvement_shell.py
git commit -m "feat(memory): the improvement page family, its reviewer access and nav"
```

### Task 6: Review and item APIs the page needs

**Files:**
- Modify: `app/api/memory_review.py`
- Modify: `src/repositories/improvement_proposals_pg.py` (`list` gains `action`)
- Modify: `src/repositories/memory_item_usage_pg.py` (`usage_for_item`)
- Modify: `src/corporate_memory/review.py` (`edited_fields` on approval)
- Modify: `cli/commands/memory_admin.py` (`proposals list --action`, `items usage`)
- Modify: `src/audit_posture.py`, `tests/test_documentation_api_triple_surface.py`, `docs/api-reference.md`
- Test: `tests/db_pg/test_memory_review_api_pg.py` (extend)

**Interfaces:**
- Produces: `GET /api/memory/proposals?action=<create|update|retire|resolve_conflict>`. It is added to the existing `status`, `target_kind` and `limit`, and the `ProposalStatus` literal includes M4's `drafted` and `evaluating`.
- Produces: `MemoryProposalSummaryOut` gains:
  - `evaluation: MemoryEvaluationSummaryOut | None` — `status`, `reason`, `baseline_rate`, `candidate_rate`, `finished_at`, from `memory_checks_repo().latest_evaluation(id)`;
  - `retargeted_from: str | None`, read from `payload.retargeted_from`.
- Produces: `GET /api/memory/items/{item_id}/usage?limit=50` → `MemoryItemUsageResponse(usage: list[MemoryItemUsageOut], totals: MemoryItemUsageTotalsOut)`.
  - `MemoryItemUsageOut`: `source`, `thread_id`, `revision`, `kind`, `user_id`, `first_seen_at`, `task_succeeded: bool | None`, `outcome_type: str | None`. The last two come from `session_facets`.
  - `MemoryItemUsageTotalsOut`: `conversations`, `delivered`, `retrieved`, `succeeded`, `with_facets`.
  - Gate: `_Reviewer` sees the item's domains.
- Produces: `MemoryItemDetailOut` gains `evidence: list[MemoryEvidenceOut]`, the union of evidence of the proposals behind its revisions, newest first, capped at 50.
- Produces: `memory_item_usage_repo().usage_for_item(item_id: str, *, limit: int) -> list[dict]` (joined to `session_facets` on `(source, thread_id)`) and `.usage_totals(item_id: str) -> dict`.
- Produces CLI: `agnes admin memory proposals list --action resolve_conflict` and `agnes admin memory items usage <item_id> [--json]`.
- Produces: `review.decide` stores `payload["edited_fields"]` on an approval. It is the sorted list of `title`, `statement`, `entities`, `audience` and `domain_ids` whose submitted value differs from the proposal's, compared after `normalise_statement` for `statement`, and it is empty when nothing changed. `_merged_payload` overwrites the original values, so without this *Loop health* (PR 4) cannot tell approved-as-is from approved-with-edits. Decisions made before this PR count as "as-is". Add `test_an_edited_approval_records_its_edited_fields` to `tests/db_pg/test_memory_review_pg.py` (*basic coverage of the new field*).

- [ ] **Step 1: Extend the API test**

Add to `tests/db_pg/test_memory_review_api_pg.py`:

```python
def test_item_usage_lists_conversations_with_their_outcome(review_client):
    client, world = review_client
    item = world.approve("bench is the is_bench flag", domains=["finance"])
    world.record_usage(item["id"], thread_id="t-1", kind="delivered", task_succeeded=True)
    world.record_usage(item["id"], thread_id="t-2", kind="retrieved", task_succeeded=None)
    body = client.get(f"/api/memory/items/{item['id']}/usage", headers=world.admin_headers()).json()
    assert body["totals"] == {"conversations": 2, "delivered": 1, "retrieved": 1, "succeeded": 1, "with_facets": 1}


def test_a_curator_of_another_domain_cannot_read_item_usage(review_client):
    client, world = review_client
    item = world.approve("net sales exclude returns", domains=["finance"])
    world.grant_curation("sales", world.user("sales1"))
    assert client.get(f"/api/memory/items/{item['id']}/usage", headers=world.headers("sales1")).status_code == 403


def test_proposals_filter_by_action(review_client):
    client, world = review_client
    world.propose("create", "a")
    world.propose("resolve_conflict", "b")
    rows = client.get("/api/memory/proposals?action=resolve_conflict", headers=world.admin_headers()).json()["proposals"]
    assert [r["action"] for r in rows] == ["resolve_conflict"]
```

`world.record_usage` writes `memory_item_usage` through `memory_item_usage_repo().record(...)` and a `session_facets` row through `session_facets_repo()`. Both are real repositories, not mocks.

*Basic coverage of the new usage route (main use case and one refusal) and the action filter.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_review_api_pg.py -q -k "usage or action"`
Expected: FAIL with 404 on `/usage` and 422 on `action`.

- [ ] **Step 3: Implement**

`memory_item_usage_pg.py`:

```python
def usage_for_item(self, item_id: str, *, limit: int) -> list[dict]:
    usage, facets = self._table, sa.table("session_facets", sa.column("source"), sa.column("thread_id"), sa.column("task_succeeded"), sa.column("outcome_type"))
    stmt = (
        sa.select(usage, facets.c.task_succeeded, facets.c.outcome_type)
        .select_from(usage.outerjoin(facets, sa.and_(facets.c.source == usage.c.source, facets.c.thread_id == usage.c.thread_id)))
        .where(usage.c.item_id == item_id)
        .order_by(usage.c.first_seen_at.desc(), usage.c.thread_id)
        .limit(limit)
    )
    with self._engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(stmt)]


def usage_totals(self, item_id: str) -> dict:
    sql = sa.text(
        "SELECT count(DISTINCT (u.source, u.thread_id)) AS conversations, "
        "count(DISTINCT (u.source, u.thread_id)) FILTER (WHERE u.kind = 'delivered') AS delivered, "
        "count(DISTINCT (u.source, u.thread_id)) FILTER (WHERE u.kind = 'retrieved') AS retrieved, "
        "count(DISTINCT (u.source, u.thread_id)) FILTER (WHERE f.task_succeeded) AS succeeded, "
        "count(DISTINCT (u.source, u.thread_id)) FILTER (WHERE f.thread_id IS NOT NULL) AS with_facets "
        "FROM memory_item_usage u LEFT JOIN session_facets f ON f.source = u.source AND f.thread_id = u.thread_id "
        "WHERE u.item_id = :item_id"
    )
    with self._engine.connect() as conn:
        return {k: int(v or 0) for k, v in conn.execute(sql, {"item_id": item_id}).mappings().one().items()}
```

The route follows `get_memory_item`: `_item_or_404`, then `reviewer.sees(item["domain_ids"])` or 403, then the two repo calls. Its docstring: "Conversations that received or retrieved this memory item, with session analysis's outcome for each. Admins, or a curator of one of its domains." Audit posture: exempt as a read (`read_reviewer_scoped`, from the closed vocabulary the existing memory reads use).

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_review_api_pg.py tests/test_documentation_api_triple_surface.py tests/test_audit_read_posture.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/api/memory_review.py src/repositories cli/commands/memory_admin.py src/audit_posture.py tests docs/api-reference.md
git commit -m "feat(memory): item usage with outcomes, item evidence, and proposal filters by action"
```

### Task 7: Retargeting a semantic proposal to memory

**Files:**
- Create: `src/corporate_memory/retarget.py`
- Modify: `app/api/memory_review.py` (`POST /api/memory/proposals/{proposal_id}/retargeting`; `_Reviewer.sees` and `list_memory_proposals` honour `admin_only`)
- Modify: `src/repositories/improvement_proposals_pg.py` (`list(..., include_admin_only: bool = True)`)
- Modify: `cli/commands/memory_admin.py` (`proposals retarget <id> --to memory [--statement …] [--domain …]`)
- Modify: `src/audit_events.py` (`memory.proposal_retargeted`), `src/audit_posture.py`, triple-surface `_EXEMPT`, `docs/api-reference.md`
- Test: `tests/db_pg/test_memory_retarget_pg.py`

**Interfaces:**
- Produces: `retarget_to_memory(proposal_id: str, *, actor_id: str, statement: str | None, domain_ids: list[str], curated: set[str] | None) -> dict`.
  - The source proposal must be `target_kind = "semantic_model"` and open. It is closed as `rejected`, with `policy_decision="retargeted"` and `decision_note="retargeted to memory as <new id>"`.
  - The new proposal is a `memory` `create`. Its statement is the request's statement, or else the semantic payload's `new_text`, or else its `current_text` plus `new_text`. It carries every evidence row copied, `payload.retargeted_from = <old id>` and `payload.retargeted_by = <actor>`.
  - The new proposal's payload carries `admin_only: true`. A semantic proposal's evidence may quote conversations about data a domain's curators cannot read, so the copy must not become visible to them just because an admin picked their domain. `_Reviewer` treats an `admin_only` proposal as invisible to curators: `sees()` returns `False`, and `list_memory_proposals` passes `include_admin_only=False` to `improvement_proposals_repo().list(...)`, which excludes `payload->>'admin_only' = 'true'` for curators. Only an admin decides it. The applied item is an ordinary item afterwards, because its statement is what the admin approved, while the evidence stays on the proposal.
  - It runs in one transaction and calls `request_memory_checks([new_id])` afterwards.
  - It raises `ReviewError(409, "proposal_not_open")`, `ReviewError(422, "unsupported_target_kind")` or `ReviewError(422, "empty_statement")`.
- Produces: `POST /api/memory/proposals/{id}/retargeting` with body `{"to": "memory", "statement"?: str, "domain_ids"?: list[str]}` → `201 MemoryProposalOut`. Admin only, because semantic proposals are admin-only. `to` accepts only `"memory"`.

- [ ] **Step 1: Write the tests**

```python
def test_a_semantic_proposal_retargets_to_memory_with_its_evidence(semantic_world):
    world = semantic_world
    old = world.semantic_proposal(new_text="Status 'N/A' means unknown, not inactive", evidence=2)
    new = retarget_to_memory(old["id"], actor_id=world.admin_id, statement=None, domain_ids=["company"], curated=None)
    assert new["target_kind"] == "memory" and new["action"] == "create"
    assert len(new["evidence"]) == 2 and new["payload"]["retargeted_from"] == old["id"]
    closed = improvement_proposals_repo().get(old["id"])
    assert closed["status"] == "rejected" and closed["policy_decision"] == "retargeted"


def test_a_curator_cannot_see_a_retargeted_proposal_in_their_domain(semantic_world):
    world = semantic_world
    old = world.semantic_proposal(new_text="Status 'N/A' means unknown", evidence=1)
    new = retarget_to_memory(old["id"], actor_id=world.admin_id, statement=None, domain_ids=["finance"], curated=None)
    world.grant_curation("finance", world.user("fin1"))
    assert world.client.get(f"/api/memory/proposals/{new['id']}", headers=world.headers("fin1")).status_code == 403
    listed = world.client.get("/api/memory/proposals", headers=world.headers("fin1")).json()["proposals"]
    assert new["id"] not in [p["id"] for p in listed]


def test_a_decided_proposal_cannot_be_retargeted(semantic_world):
    old = semantic_world.semantic_proposal(new_text="x", evidence=1, status="rejected")
    with pytest.raises(ReviewError) as exc:
        retarget_to_memory(old["id"], actor_id="admin", statement=None, domain_ids=[], curated=None)
    assert exc.value.code == "proposal_not_open"
```

*Basic coverage of a new action: the main use case and one refusal. The curator test is exception 2, a security property: evidence never reaches a curator through a retarget.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_retarget_pg.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `retarget.py`**

```python
from __future__ import annotations

from src.corporate_memory.checks import request_memory_checks
from src.corporate_memory.review import ReviewError
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import OPEN_STATUSES
from src.semantic.annotation_review import TARGET_KIND as SEMANTIC

EVIDENCE_FIELDS = (
    "evidence_kind",
    "source",
    "thread_id",
    "user_id",
    "signal_kind",
    "statement",
    "evidence_quote",
    "conversation_end",
    "confirmed_by_user",
)


def _statement(payload: dict, override: str | None) -> str:
    if override and override.strip():
        return override.strip()
    return str(payload.get("new_text") or "").strip()


def retarget_to_memory(
    proposal_id: str, *, actor_id: str, statement: str | None, domain_ids: list[str], curated: set[str] | None
) -> dict:
    proposals = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        source = proposals.lock(proposal_id, conn=conn)
        if source is None or source["status"] not in OPEN_STATUSES:
            raise ReviewError(409, "proposal_not_open")
        if source["target_kind"] != SEMANTIC:
            raise ReviewError(422, "unsupported_target_kind")
        payload = source.get("payload") or {}
        text = _statement(payload, statement)
        if not text:
            raise ReviewError(422, "empty_statement")
        full = proposals.get(proposal_id) or {}
        created = proposals.create(
            action="create",
            subject=source["subject"],
            payload={
                "title": source["subject"],
                "statement": text,
                "audience": "all",
                "domain_ids": list(domain_ids),
                "conflict_item_ids": [],
                "retargeted_from": proposal_id,
                "retargeted_by": actor_id,
                "admin_only": True,
            },
            created_by=actor_id,
            directive_findings=[f.to_dict() for f in scan_for_agent_directives(text)],
            evidence=[{k: e.get(k) for k in EVIDENCE_FIELDS} for e in full.get("evidence") or []],
            conn=conn,
        )
        proposals.mark_decided(
            proposal_id,
            status="rejected",
            decided_by=actor_id,
            note=f"retargeted to memory as {created['id']}",
            policy_decision="retargeted",
            payload=payload,
            directive_findings=list(source.get("directive_findings") or []),
            conn=conn,
        )
    request_memory_checks([created["id"]])
    return proposals.get(created["id"]) or created
```

`curated` is accepted for symmetry with `decide`. It is always `None` here, because the route is admin-only. The route maps `ReviewError` through `_review_error`, writes `memory.proposal_retargeted` through `log_safe` with `{"from": id, "to": new_id}`, and answers 201.

- [ ] **Step 4: Run the tests and the gates the route touches**

Run: `.venv/bin/pytest tests/db_pg/test_memory_retarget_pg.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_documentation_api_triple_surface.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/corporate_memory/retarget.py app/api/memory_review.py cli/commands/memory_admin.py src/audit_events.py src/audit_posture.py tests docs/api-reference.md
git commit -m "feat(memory): retarget a semantic-layer proposal to memory, keeping its evidence"
```

### Task 8: Open questions — state, grouping, API and CLI

**Files:**
- Create: `migrations/versions/<head+1>_memory_open_questions.py`
- Modify: `src/models/memory_signals.py` (model `MemoryOpenQuestion`), `src/models/__init__.py`
- Create: `src/repositories/memory_open_questions_pg.py`; register `memory_open_questions_repo` in `src/repositories/__init__.py` (`PG` only)
- Create: `src/corporate_memory/open_questions.py`
- Modify: `src/repositories/memory_signals_pg.py` (`knowledge_missing_groups`; `_CONFLICT_KEYS` and a partial unique index for origin `open_question`; `record_direct` gains `signal_kind`)
- Create: `app/api/memory_open_questions.py` (router registered in `app/main.py`)
- Modify: `cli/commands/memory_admin.py` (`questions list|answer|dismiss|reopen`)
- Modify: `src/audit_events.py`, `src/audit_posture.py`, triple-surface `_EXEMPT`, `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py`, `tests/db_pg/test_get_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`)
- Test: `tests/db_pg/test_memory_open_questions_pg.py`

**The model.**
- An open question is the set of `knowledge_missing` signals at `SIGNALS_PROMPT_VERSION` whose `normalise_statement(subject)` is equal. That value is the `question_key`, and the URL carries its SHA-256 hex prefix (16 characters), `question_id`.
- State lives in `memory_open_questions`, one row per decided key: `question_key` (PK), `question_id` (unique), `status` (`answered` or `dismissed`), `decided_by`, `decided_at`, `answer_signal_id`, `note`, and `considered_threads` (JSONB, the sorted `source/thread_id` keys of every conversation in the group when it was decided).
- Undecided questions have no row.
- A decided question is shown as open again only when its group now holds a conversation that is not in `considered_threads` (Review Focus 4). Neither `created_at` nor `conversation_end` decides this. A re-extraction deletes and reinserts a conversation's signals with a fresh `created_at`, even when nothing changed, and a backfill can bring in an old conversation the reviewer never saw. Comparing conversation identities gets both cases right.

**Interfaces:**
- Produces: `memory_signals_repo().knowledge_missing_groups(*, prompt_version: int, limit: int) -> list[dict]`. Keys per group: `question_key`, `subject` (the latest), `signals`, `distinct_users`, `conversations`, `first_seen_at`, `last_seen_at`, `samples` (up to 3 `{source, thread_id, conversation_end}`) and `threads` (every `source/thread_id` key in the group, which the reopen rule compares with `considered_threads`). Grouping happens in SQL on `lower(regexp_replace(btrim(subject), '\s+', ' ', 'g'))`, then re-keyed in Python with `normalise_statement`, merging groups whose Python keys collide. The SQL key is a superset prefilter; the Python normaliser is the one used elsewhere (R13).
- Produces: `list_open_questions(*, include_decided: bool, limit: int) -> list[OpenQuestion]` in `src/corporate_memory/open_questions.py`. `OpenQuestion` holds `question_id`, `question_key`, `subject`, `status` (`open`, `answered` or `dismissed`), `reopened: bool`, the counts and samples, `decided_by`, `decided_at` and `answer_signal_id`.
- Produces: `answer_open_question(question_id, *, answer: str, actor: dict) -> dict`.
  - It writes a direct signal through `record_direct` with origin `open_question`, kind `user_taught`, source `open_question`, `thread_id=question_id`, `capture_id=<uuid>`, `subject=<question>`, `statement=<answer>`, `confirmed_by_user=True`, the actor's `user_id`, and `pii_findings` from the explicit-capture masking.
  - It upserts the state row as `answered`, calls `enqueue_direct_improvement()`, and returns the state.
  - It raises `OpenQuestionError(404, "question_not_found")` or `(422, "empty_answer")`.
- Produces: `dismiss_open_question(question_id, *, actor, note)` and `reopen_open_question(question_id)`. Reopen deletes the row.
- Produces the routes, all `require_admin` and all answering `501 requires_postgres_backend` on DuckDB:
  - `GET /api/memory/open-questions?include_decided=false&limit=50` → `OpenQuestionListResponse`;
  - `POST /api/memory/open-questions/{question_id}/answer` with `{"answer": str (1–4000)}` → `OpenQuestionOut`;
  - `PUT /api/memory/open-questions/{question_id}/dismissal` with `{"note"?: str}` → `OpenQuestionOut`;
  - `DELETE /api/memory/open-questions/{question_id}/dismissal` → `OpenQuestionOut`.
- Audit actions: `memory.open_question_answered`, `memory.open_question_dismissed` and `memory.open_question_reopened`.

- [ ] **Step 1: Write the tests**

```python
def _missing(world, subject, user, minutes_ago):
    world.signal("knowledge_missing", subject=subject, user_id=user, created_minutes_ago=minutes_ago)


def test_signals_with_one_question_group_with_distinct_users(open_world):
    _missing(open_world, "Do trainee hours count toward utilization?", "u1", 30)
    _missing(open_world, "do trainee hours count toward  utilization?", "u2", 20)
    _missing(open_world, "Is the fiscal year July to June?", "u1", 10)
    rows = list_open_questions(include_decided=False, limit=50)
    first = next(r for r in rows if "trainee" in r.subject.lower())
    assert (first.signals, first.distinct_users, first.status) == (2, 2, "open")
    assert len(rows) == 2


def test_answering_writes_a_signal_and_hides_the_question(open_world):
    _missing(open_world, "Do trainee hours count toward utilization?", "u1", 30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    answer_open_question(question.question_id, answer="No; utilization counts billable consultant hours only.", actor=open_world.admin)
    assert list_open_questions(include_decided=False, limit=50) == []
    signal = memory_signals_repo().list_signals(kind="user_taught", limit=5)[0]
    assert signal["origin"] == "open_question" and signal["confirmed_by_user"] is True


def test_new_signals_reopen_a_decided_question(open_world):
    _missing(open_world, "Do trainee hours count toward utilization?", "u1", 30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    dismiss_open_question(question.question_id, actor=open_world.admin, note=None)
    _missing(open_world, "Do trainee hours count toward utilization?", "u3", 0)
    reopened = list_open_questions(include_decided=False, limit=50)
    assert [q.reopened for q in reopened] == [True]


def test_recapturing_a_considered_conversation_does_not_reopen(open_world):
    thread = open_world.signal("knowledge_missing", subject="Is the fiscal year July to June?", user_id="u1", created_minutes_ago=30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    answer_open_question(question.question_id, answer="Yes, July to June.", actor=open_world.admin)
    open_world.recapture(thread)
    assert list_open_questions(include_decided=False, limit=50) == []


def test_an_empty_answer_is_refused(open_world):
    _missing(open_world, "Q?", "u1", 5)
    question = list_open_questions(include_decided=False, limit=50)[0]
    with pytest.raises(OpenQuestionError) as exc:
        answer_open_question(question.question_id, answer="   ", actor=open_world.admin)
    assert exc.value.code == "empty_answer"
```

`open_world.signal(...)` writes `memory_signals` rows through `replace_for_conversation`, one conversation per call, sets `created_at` with an `UPDATE` for the time offset, and returns the `(source, thread_id)`. `open_world.recapture(thread)` calls `replace_for_conversation` again for that conversation with the same rows, which is what a re-extraction does.

*Basic coverage of the new feature (main use case, one refusal, one boundary), plus Review Focus 4. The grouping SQL is exception 3, non-obvious logic.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_open_questions_pg.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: The migration and model**

```python
revision = "<head+1>_memory_open_questions"
down_revision = "<head>"


def upgrade() -> None:
    op.create_table(
        "memory_open_questions",
        sa.Column("question_key", sa.Text, primary_key=True),
        sa.Column("question_id", sa.String, nullable=False, unique=True),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("decided_by", sa.String, nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("answer_signal_id", sa.String, nullable=True),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("considered_threads", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint("status IN ('answered', 'dismissed')", name="ck_memory_open_questions_status"),
    )
    op.create_index(
        "uq_memory_signals_open_question",
        "memory_signals",
        ["source", "thread_id", "capture_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'open_question'"),
    )


def downgrade() -> None:
    op.drop_index("uq_memory_signals_open_question", table_name="memory_signals")
    op.drop_table("memory_open_questions")
```

Add the index to `MemorySignal.__table_args__`, and `"open_question": (("source", "thread_id", "capture_id"), "origin = 'open_question'")` to `_CONFLICT_KEYS`. Check the migration with `tests/db_pg/test_data_migration.py` and the schema-parity guard, and add the table to `scripts/migrate_duckdb_to_pg/__init__.py`'s PG-only list as M4 did.

- [ ] **Step 4: The grouping query**

```python
def knowledge_missing_groups(self, *, prompt_version: int, limit: int) -> list[dict[str, Any]]:
    sql = sa.text(
        "WITH s AS (SELECT id, source, thread_id, user_id, subject, conversation_end, created_at, "
        "lower(regexp_replace(btrim(subject), '\\s+', ' ', 'g')) AS k FROM memory_signals "
        "WHERE signal_kind = 'knowledge_missing' AND prompt_version = :pv AND withdrawn_at IS NULL) "
        "SELECT k, (array_agg(subject ORDER BY created_at DESC))[1] AS subject, count(*) AS signals, "
        "count(DISTINCT user_id) AS distinct_users, count(DISTINCT (source, thread_id)) AS conversations, "
        "min(created_at) AS first_seen_at, max(created_at) AS last_seen_at, "
        "(array_agg(json_build_object('source', source, 'thread_id', thread_id, 'conversation_end', conversation_end) "
        "ORDER BY created_at DESC))[1:3] AS samples, "
        "array_agg(DISTINCT source || '/' || thread_id) AS threads "
        "FROM s GROUP BY k ORDER BY count(DISTINCT user_id) DESC, max(created_at) DESC LIMIT :limit"
    )
    with self._engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sql, {"pv": prompt_version, "limit": limit})]
```

`open_questions.py` re-keys each row with `normalise_statement(row["subject"])`. It merges colliding rows by summing `signals` and `conversations`, takes the max of `distinct_users` (a lower bound, stated in the API description) and the max of `last_seen_at`. It derives `question_id = sha256(key)[:16]` and joins `memory_open_questions_repo().by_keys(keys)`. To compare against `considered_threads`, it needs the full conversation list of each group, not the three samples. So `knowledge_missing_groups` also returns `threads` (the last column of the query above); merged groups take the union. `answer_open_question` and `dismiss_open_question` store that list as `considered_threads`.

- [ ] **Step 5: Routes and CLI.** Follow `app/api/memory_signals.py` for the router and `require_admin`. Typed `OpenQuestionOut`; docstrings are the OpenAPI text. CLI commands:
  - `agnes admin memory questions list [--all] [--json]`;
  - `agnes admin memory questions answer <question_id> --answer "…"`;
  - `agnes admin memory questions dismiss <question_id> [--note …]`;
  - `agnes admin memory questions reopen <question_id>`.

- [ ] **Step 6: Run the tests and gates**

Run: `.venv/bin/pytest tests/db_pg/test_memory_open_questions_pg.py tests/db_pg/test_data_migration.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" -q`
Expected: PASS. Then run `alembic heads` and expect one head.

- [ ] **Step 7: Commit**

```bash
git add migrations src app cli tests docs/api-reference.md
git commit -m "feat(memory): open questions from knowledge_missing signals, answered as signals or dismissed"
```

R4 (#3877) is covered here: open questions read signals by kind, never by the consumption watermark.

### Task 9: The Review tab and the proposal page

**Files:**
- Create: `web/src/features/improvement/api.ts`, `web/src/features/improvement/types.ts`, `web/src/features/improvement/proposal-columns.tsx`, `web/src/features/improvement/proposal-sections.tsx`
- Create: `web/src/routes/admin/improvement/index.tsx`, `web/src/routes/admin/improvement/proposals/$proposalId.tsx`
- Test: `web/src/routes/admin/improvement/index.test.tsx`, `web/src/routes/admin/improvement/proposals/$proposalId.test.tsx`

**Interfaces:**
- Produces `improvementApi(api: ApiClient)`, with these methods and the routes they call:

| Method | Route |
|---|---|
| `proposals(params)` | `GET /api/memory/proposals` |
| `proposal(id)` | `GET /api/memory/proposals/{proposal_id}` |
| `decide(id, body)` | `PATCH /api/memory/proposals/{proposal_id}` |
| `requeueChecks(id)` | `POST /api/memory/proposals/{proposal_id}/evaluations` |
| `retarget(id, body)` | `POST /api/memory/proposals/{proposal_id}/retargeting` |
| `checks(params)` | `GET /api/memory/checks` |
| `check(id)` | `GET /api/memory/checks/{check_id}` |
| `items(params)` | `GET /api/memory/items` |
| `item(id)` | `GET /api/memory/items/{item_id}` |
| `itemUsage(id)` | `GET /api/memory/items/{item_id}/usage` |
| `retire(id, note)` | `POST /api/memory/items/{item_id}/retire` |
| `annotations()` | `GET /api/admin/semantic-annotations` |
| `openQuestions(params)` | `GET /api/memory/open-questions` |
| `answer(id, text)` | `POST /api/memory/open-questions/{question_id}/answer` |
| `dismissQuestion(id, note)` | `PUT /api/memory/open-questions/{question_id}/dismissal` |
| `reopenQuestion(id)` | `DELETE /api/memory/open-questions/{question_id}/dismissal` |

  Each method unwraps through `web/src/api/errors.ts`, following `web/src/features/user-memory/api.ts`.

**Review (`index.tsx`):** `IndexPage` in single-list mode.
- `header`: "Improvement".
- `tabs`: `<SectionTabs items={sectionTabsFor(bootstrap, path)} />`.
- `views`: `ViewTabs` with counts for *Waiting* (`unverified`, `verified`, `drafted`, `evaluating`), *Applied* and *Rejected*.
- `search` over title and statement, client-side.
- `facets`: *Target* (memory, semantic layer; admins only), *Action*, *Domain*.
- `body` columns:
  - title;
  - action;
  - target (only when semantic proposals are visible);
  - support (distinct users);
  - check: the evaluation status, with the reason as a `Badge`;
  - audience hint: shown when it is not `org-wide` (#3877 D2);
  - directive finding: a warning badge;
  - created.
- A row links to the proposal page.
- `empty`: "Nothing is waiting for review." `nothingFound` keeps the default.

**Proposal page (`$proposalId.tsx`):** `DetailPage`.
- `header`: title, subtitle `action · target`, `status` badge, `back` to `/admin/improvement`. The `secondaryAction` is "Approve" (opens the decision `DialogShell`); `menu` holds "Reject", "Re-run checks" and, for semantic proposals, "Move to memory".
- `notes`:
  - a `Note` when `directive_findings` is not empty;
  - a `Note` when the audience hint is not `org-wide` ("Suggested for a narrower audience; set the audience before approving");
  - a `Note` when `retargeted_from` is set.
- `sections`:
  1. *Statement*: the statement, and for `update` or `resolve_conflict` the current item's statement beside it. This is two `FactList` rows, "Now" and "Proposed", not a rendered diff.
  2. *Evidence*: `RelatedList` of evidence rows (signal kind, quote, conversation link to `/admin/sessions/<source>/<thread_id>` when that page exists for the source, user, date; withdrawn rows marked).
  3. *Checks*: from `checks({proposal_id})` and the summary's `evaluation`. It shows the baseline rate, candidate rate and reason, and per check the question, expectations and run verdicts.
  4. *Semantic edit* (semantic proposals only): address, op, base text, new text, probe verdict.
- **Decision dialog** (`DialogShell`). Fields: title, statement, audience (a `ChoiceList` of `all` and the caller's visible groups as `group:<id>`) and domains (`ChoiceList` from `/api/memory/domains`). Note is optional. Submit calls `decide(id, {decision: "approve", ...edits})`. On `409 proposal_not_open` it toasts and refetches.
- **Reject** is a `ConfirmAction` with an optional note.
- **Move to memory** is a `DialogShell` with the statement prefilled from `new_text` and domains. On success it navigates to the new proposal.

- [ ] **Step 1: Write the route tests (main use case only)**

```tsx
import { describe, expect, it } from 'vitest'
import { renderRoute, mockApi } from '../../../test/route-harness'

describe('/admin/improvement/proposals/$proposalId', () => {
  it('approves an edited statement', async () => {
    const api = mockApi({
      'GET /api/memory/proposals/{proposal_id}': { id: 'mprop_1', action: 'create', status: 'verified', title: 'Bench', statement: 'Bench is is_bench', evidence: [], target_kind: 'memory', audience: 'all', domain_ids: [], conflict_item_ids: [], directive_findings: [], support_distinct_users: 2 },
      'GET /api/memory/checks': { checks: [] },
      'PATCH /api/memory/proposals/{proposal_id}': { proposal: { id: 'mprop_1', status: 'applied' }, item: { id: 'mitem_1' } },
    })
    const screen = await renderRoute('/admin/improvement/proposals/mprop_1', { api, baseUrl: 'http://localhost' })
    await screen.user.click(await screen.findByRole('button', { name: 'Approve' }))
    await screen.user.clear(screen.getByLabelText('Statement'))
    await screen.user.type(screen.getByLabelText('Statement'), 'Bench is the is_bench flag')
    await screen.user.click(screen.getByRole('button', { name: 'Approve and apply' }))
    expect(api.calls('PATCH /api/memory/proposals/{proposal_id}')[0].body).toMatchObject({ decision: 'approve', statement: 'Bench is the is_bench flag' })
  })
})
```

Use whatever route harness `web/src/routes/me/memories.test.tsx` uses. If its helper names differ from `renderRoute` and `mockApi`, use those. The Review index test lists two proposals and asserts that one row links to the proposal path.

*SPA recipe: a route test beside each route, main use case only.*

- [ ] **Step 2: Implement both routes and the feature files**

- [ ] **Step 3: Run the web checks**

Run: `pnpm --dir web check`
Expected: lint, format, typecheck, tests and build pass, including `archetype-guard`, `header-actions-guard`, `list-toolbar-guard` and `detail-header-guard`.

- [ ] **Step 4: Commit**

```bash
git add web/src/features/improvement web/src/routes/admin/improvement
git commit -m "feat(web): the Review tab and proposal page on /admin/improvement"
```

### Task 10: Memory items, Conflicts, Source gaps and Open questions tabs

**Files:**
- Create: `web/src/routes/admin/improvement/items/index.tsx`, `web/src/routes/admin/improvement/items/$itemId.tsx`, `web/src/routes/admin/improvement/conflicts.tsx`, `web/src/routes/admin/improvement/source-gaps.tsx`, `web/src/routes/admin/improvement/questions.tsx`
- Create: `web/src/features/improvement/item-columns.tsx`, `web/src/features/improvement/item-sections.tsx`, `web/src/features/improvement/question-columns.tsx`
- Test: one `.test.tsx` beside each new route, main use case only

**Memory items (`items/index.tsx`):** `IndexPage`.
- `views`: *Active*, *Retired*.
- `search`.
- `facets`: *Domain*, *Verification* (`verified`, `unverified`, `failing` once PR 4 lands).
- Columns: title, revision, domains, audience, verification, updated.
- Rows link to the item page.

**Item page (`items/$itemId.tsx`):** `DetailPage`.
- `header`: title and status. `menu`: "Retire" (`ConfirmAction` with a note).
- `sections`:
  1. *Statement*;
  2. *Revisions* (`RelatedList`: revision, statement excerpt, proposal link, by, when);
  3. *Evidence* (from `MemoryItemDetailOut.evidence`);
  4. *Checks* (`checks({item_id})`, each with its last runs);
  5. *Usage*: a `FactStrip` of the totals (conversations, delivered, retrieved, succeeded out of those with an outcome), then a `RelatedList` of usage rows.

**Conflicts (`conflicts.tsx`):** `IndexPage` over `proposals({action: "resolve_conflict"})`.
- `views`: *Open*, *Settled*.
- Columns: subject, the conflicting items' titles (from `conflict_item_ids`, resolved through `item(id)` queries batched by React Query), support, created.
- A row links to the proposal page, where the decision dialog settles it.

**Source gaps (`source-gaps.tsx`):** `IndexPage` in sections mode.
- `IndexSection` *Open gaps*: `proposals({target_kind: "semantic_model"})` open ones. Columns: model, address, op, probe verdict, support, created.
- `IndexSection` *Annotations*: `annotations()`. Columns: model, address, status, status reason, created.

**Open questions (`questions.tsx`):** `IndexPage`.
- `views`: *Open*, *Answered*, *Dismissed*.
- Columns: question, people asking (`distinct_users`), conversations, last asked, and a "Reopened" badge when `reopened`.
- `rowActions`: "Answer" (a `DialogShell` with a textarea field, calling `answer(id, text)`, then a toast: "Sent to review as a proposal after the next improvement run"), "Dismiss" (`ConfirmAction` with a note), "Reopen" (on decided rows).

- [ ] **Step 1: Write the route tests.** Items: open an item and see the usage totals. Questions: answer a question and assert the POST body. Conflicts and Source gaps: a row renders, with a link.

- [ ] **Step 2: Implement the five routes**

- [ ] **Step 3: Run the web checks**

Run: `pnpm --dir web check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add web/src
git commit -m "feat(web): memory items, conflicts, source gaps and open questions on /admin/improvement"
```

### Task 11: Glossary, docs, changelog, C4 and the PR 2 gates

**Files:**
- Modify: `GLOSSARY.md` (`## Memory`)
- Modify: `docs/corporate-memory-v2.md` (a section "The improvement page (M6)")
- Modify: `app/user_docs/admin-guide.md` (the corporate memory paragraph links `/admin/improvement`)
- Modify: `docs/c4/` and generated figures
- Create: `changelog.d/memory-improvement-page.md`

- [ ] **Step 1: Glossary** (apply `.claude/skills/agnes-domain-language/SKILL.md`; test each term against the edge cases named)

```markdown
**Improvement Loop**:
How Agnes learns from use: conversations yield memory signals, the improvement agent turns them into improvement proposals, memory checks test them, a person or a configured policy decides, and what is approved is delivered and checked again over time. Reviewers work it on one page.
_Avoid_: Learning pipeline, memory pipeline, feedback loop (alone)

**Open Knowledge Question**:
Something people needed the organisation to have decided or written down, and it had not, gathered from every conversation that ran into it. A reviewer answers it, which becomes an improvement proposal like any taught fact, or dismisses it.
_Avoid_: Knowledge gap (confusable with a gap in a written-down source), open question (alone), missing knowledge
```

Edge cases to test before adding them:
- An answered question that people keep asking: it reopens, so "answered" is a state, not an end.
- A question about a dataset field (is it a source gap?): no, a source gap says a written source is wrong or silent; an open question says no decision exists.
- Two phrasings of one question: one entry only when their normalised wording matches. The definition says "gathered", not "deduplicated by meaning".

- [ ] **Step 2: Reference doc.** Add to `docs/corporate-memory-v2.md`:
- the tab list and who sees which tab;
- retargeting (semantic → memory only, and why);
- open questions (grouping, answer as a signal, dismissal, reopening, admin only);
- the new routes and CLI commands.

- [ ] **Step 3: C4.** Add `memory_open_questions` to the corporate memory component's datastores, and the web page to the web container. Follow `docs/c4/README.md`, then run `python3 scripts/c4.py generate`.

- [ ] **Step 4: Changelog fragment** (`changelog.d/memory-improvement-page.md`)

```markdown
### Added
- **The improvement page for rebuilt corporate memory (`/admin/improvement`, behind `corporate_memory_v2.enabled`, Postgres-only).** Reviewers, including memory curators who are not admins, see every proposal with its evidence, support, check result and suggested audience, edit and approve or reject it, and browse memory items with their revisions, evidence, checks and the conversations that used them. Admins also see source gaps with their annotations, can move a semantic-layer proposal to memory, and get open knowledge questions: what people needed the organisation to have decided, grouped from conversations, which they can answer (the answer goes to review as a proposal) or dismiss. New routes `GET /api/memory/items/{id}/usage`, `POST /api/memory/proposals/{id}/retargeting` and `/api/memory/open-questions`, with matching `agnes admin memory` commands.
```

- [ ] **Step 5: Gates**

```bash
source .venv/bin/activate
make update-openapi-snapshot && pnpm --dir web gen:api
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py tests/test_glossary*.py tests/test_c4*.py tests/test_web_pages_manifest.py -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" tests/test_api_response_typing_ratchet.py tests/test_api_design_rules.py tests/db_pg/test_data_migration.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_shared_app_contract.py -q
pnpm --dir web check
alembic heads
```

Expected: everything passes and there is one Alembic head. The endpoint gates are deselected from the lanes, so they run by hand here. `app/main.py` changes, so CI samples every area on the PR.

- [ ] **Step 6: Commit, push, open the PR** (ready, `Refs #3837`, auto-fix and auto-merge armed). The body lists each new test's exception, the rulings 1, 3 and 5 above, and "#3877 R4 and D2 (shows the hint) covered".

```bash
git add GLOSSARY.md docs app/user_docs changelog.d/memory-improvement-page.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "docs(memory): the improvement page in the glossary, reference doc, C4 model and changelog"
```

---

## PR 3 — `/memory/items`: what a user receives, dismissal and problem reports, user docs

### Task 12: Dismissals and the delivery selection

**Files:**
- Create: `migrations/versions/<head+1>_memory_item_dismissals.py`
- Modify: `src/models/memory_items.py` (`MemoryItemDismissal`), `src/models/__init__.py`
- Modify: `src/repositories/memory_items_pg.py` (`dismiss`, `restore`, `dismissed_ids_for(user_ids)`)
- Modify: `src/corporate_memory/delivery.py` (`DeliveryAudience.dismissed`, `audience_for`, `admits`)
- Modify: `tests/fixtures/memory_delivery/regression_slice.yaml`, `tests/db_pg/_memory_delivery_util.py`, `tests/db_pg/test_memory_delivery_slice_pg.py`
- Test: `tests/db_pg/test_memory_dismissals_pg.py`

**Interfaces:**
- Produces the table `memory_item_dismissals`: `(user_id String, item_id String FK memory_items ON DELETE CASCADE, dismissed_at timestamptz default now)`, PK `(user_id, item_id)`, index on `item_id`. The same migration adds the partial unique index `uq_memory_signals_item_report` on `memory_signals (source, thread_id, capture_id) WHERE origin = 'item_report'`, which Task 13's problem reports need.
- Produces `memory_items_repo()`:
  - `.dismiss(user_id, item_id) -> bool` (`ON CONFLICT DO NOTHING`);
  - `.restore(user_id, item_id) -> bool`;
  - `.dismissed_ids_for(user_ids: Sequence[str]) -> frozenset[str]`, the items dismissed by **every** listed user (an intersection; empty input gives an empty set).
- Produces `DeliveryAudience.dismissed: frozenset[str] = frozenset()`. `admits` returns `False` when `item["id"] in audience.dismissed`.
  - `audience_for` fills it with `dismissed_ids_for([user_id])` for a person, and `dismissed_ids_for(_people_behind(principal))` for a principal.
  - Admins are not exempt: their dismissals apply to their own sessions.
  - The check runner has no dismissals by construction, since it never dismisses.

- [ ] **Step 1: Write the tests**

```python
def test_dismissal_narrows_only_its_owner_on_every_surface(delivery_world):
    world = delivery_world
    item = world.approve("returns window is 30 days", domains=["company"], audience="all")
    world.dismiss("both1", item["id"])
    assert item["id"] not in world.bundle_ids("both1")
    assert item["id"] not in world.domain_bundle_ids("both1", "company")
    assert world.manifest_hash("both1", "company") == world.domain_bundle_md5("both1", "company")
    assert item["id"] not in world.search_ids("both1", "returns window")
    assert item["id"] in world.bundle_ids("fin1")


def test_a_shared_session_drops_an_item_only_when_everyone_dismissed_it(delivery_world):
    world = delivery_world
    item = world.approve("fiscal year starts in July", domains=["company"], audience="all")
    world.dismiss("both1", item["id"])
    assert item["id"] in world.co_session_bundle_ids(["both1", "fin1"])
    world.dismiss("fin1", item["id"])
    assert item["id"] not in world.co_session_bundle_ids(["both1", "fin1"])


def test_restoring_brings_it_back(delivery_world):
    world = delivery_world
    item = world.approve("bench is the is_bench flag", domains=["company"], audience="all")
    world.dismiss("both1", item["id"])
    world.restore("both1", item["id"])
    assert item["id"] in world.bundle_ids("both1")
```

The helpers `bundle_ids`, `domain_bundle_ids`, `manifest_hash`, `domain_bundle_md5` and `search_ids` already exist in `_memory_delivery_util.MemoryWorld` (M3). Add `dismiss`, `restore` and `co_session_bundle_ids`; the last builds a `SessionPrincipal` with those participants.

Also add two lessons to `regression_slice.yaml`, each with a `dismissed_by:` list. The slice test asserts that dismissers never receive them and everyone else in the audience still does.

*Exception 2, a security property: a dismissal never narrows another person's delivery. Exception 5: the delivery slice, extended. Review Focus 1.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_dismissals_pg.py tests/db_pg/test_memory_delivery_slice_pg.py -q`
Expected: FAIL (`dismiss` is not defined).

- [ ] **Step 3: Implement**

`delivery.py`:

```python
@dataclass(frozen=True)
class DeliveryAudience:
    groups: frozenset[str]
    domain_ids: frozenset[str] | None
    restricted: bool = False
    dismissed: frozenset[str] = frozenset()


def admits(audience: DeliveryAudience, item: Mapping, *, domain_id: str | None = None) -> bool:
    if item.get("status") != ITEM_ACTIVE or item.get("id") in audience.dismissed:
        return False
    ...
```

In `audience_for`, compute `dismissed = memory_items_repo().dismissed_ids_for(people)` once, and pass it into every `DeliveryAudience(...)` it returns. `people` is `_people_behind(subject)` for principals and `[user_id]` for a person. The unknown-user branch passes nothing.

`memory_items_pg.py`:

```python
def dismissed_ids_for(self, user_ids: Sequence[str]) -> frozenset[str]:
    people = sorted({u for u in user_ids if u})
    if not people:
        return frozenset()
    sql = sa.text(
        "SELECT item_id FROM memory_item_dismissals WHERE user_id = ANY(:people) "
        "GROUP BY item_id HAVING count(DISTINCT user_id) = :n"
    )
    with self._engine.connect() as conn:
        return frozenset(r[0] for r in conn.execute(sql, {"people": people, "n": len(people)}))
```

- [ ] **Step 4: Run the tests, then the CBB regression slice** (criterion 12: every delivery change runs it)

Run: `.venv/bin/pytest tests/db_pg/test_memory_dismissals_pg.py tests/db_pg/test_memory_delivery_slice_pg.py tests/db_pg/test_data_migration.py -q`
Expected: PASS. Then run `alembic heads` and expect one head.

- [ ] **Step 5: Commit**

```bash
git add migrations src tests
git commit -m "feat(memory): a person can dismiss a memory item; delivery leaves it out for them alone"
```

### Task 13: The user API, problem reports and the CLI

**Files:**
- Create: `app/api/memory_received.py` (router registered in `app/main.py`)
- Create: `src/corporate_memory/item_reports.py`
- Modify: `src/repositories/memory_signals_pg.py` (`_CONFLICT_KEYS["item_report"]`, `record_direct(..., signal_kind=...)`, the partial unique index, in this PR's migration from Task 12)
- Create: `cli/commands/memory_user.py` (`agnes memory items list|dismiss|restore|report`), registered in `cli/main.py`
- Modify: `src/audit_events.py`, `src/audit_posture.py`, triple-surface `_EXEMPT`, `docs/api-reference.md`, the endpoint smoke and parity sweeps
- Test: `tests/db_pg/test_memory_received_api_pg.py`

**Interfaces:**
- `GET /api/memory/received?include_dismissed=false` → `ReceivedItemsResponse(items: list[ReceivedItemOut])`.
  - `ReceivedItemOut`: `id`, `revision`, `title`, `statement`, `domain_ids`, `domain_names`, `audience`, `evidence_count` (distinct conversations across the revisions' proposals), `dismissed: bool`, `updated_at`.
  - The list is every item `select_items(audience_for(user))` admits, plus, when `include_dismissed`, the ones `admits` would admit with `dismissed` empty and that the user dismissed.
  - Any signed-in person (`require_person_credential`). It answers `501` on DuckDB, and an empty list when memory is off.
- `PUT /api/memory/received/{item_id}/dismissal` → `ReceivedItemOut`. It answers 404 `item_not_found` when the item is not one the caller receives.
- `DELETE /api/memory/received/{item_id}/dismissal` → `ReceivedItemOut`.
- `POST /api/memory/received/{item_id}/reports` with `{"note": str (1–2000)}` → `202 {"status": "queued_for_review"}`.
  - `report_item(item, *, user, note)` writes a direct signal with origin `item_report`, kind `user_corrected`, source `memory_item`, `thread_id=item_id`, `capture_id=<uuid>` and `subject=<item title>`. The statement is `"<item statement>" is wrong or incomplete: <note>`, masked and directive-scanned like explicit capture. Then it calls `enqueue_direct_improvement()`.
  - It is limited to 5 reports per user per day through `count_direct_since(origin="item_report", ...)`, answering `429 report_limit`.
  - The improvement agent's retrieval then finds the reported item as the nearest candidate, so the decision is an `update`, `retire` or `resolve_conflict` against it, or `no_change`.
- Audit actions: `memory.item_dismissed`, `memory.item_restored` and `memory.item_reported`. No note text goes into the audit record.

- [ ] **Step 1: Write the tests**

```python
def test_a_person_lists_dismisses_and_restores_what_they_receive(received_client):
    client, world = received_client
    item = world.approve("returns window is 30 days", domains=["company"], audience="all")
    headers = world.headers("both1")
    assert [i["id"] for i in client.get("/api/memory/received", headers=headers).json()["items"]] == [item["id"]]
    assert client.put(f"/api/memory/received/{item['id']}/dismissal", headers=headers).json()["dismissed"] is True
    assert client.get("/api/memory/received", headers=headers).json()["items"] == []
    client.delete(f"/api/memory/received/{item['id']}/dismissal", headers=headers)
    assert len(client.get("/api/memory/received", headers=headers).json()["items"]) == 1


def test_an_item_outside_the_callers_audience_is_404(received_client):
    client, world = received_client
    item = world.approve("payroll closes on the 25th", domains=["finance"], audience="group:Finance")
    assert client.put(f"/api/memory/received/{item['id']}/dismissal", headers=world.headers("sales1")).status_code == 404


def test_a_report_writes_one_user_corrected_signal(received_client):
    client, world = received_client
    item = world.approve("returns window is 30 days", domains=["company"], audience="all")
    response = client.post(f"/api/memory/received/{item['id']}/reports", json={"note": "It is 14 days since March"}, headers=world.headers("both1"))
    assert response.status_code == 202
    signal = memory_signals_repo().list_signals(kind="user_corrected", limit=1, include_direct=True, prompt_version=0)[0]
    assert signal["origin"] == "item_report" and signal["thread_id"] == item["id"]
```

*Basic coverage of the new feature: the main use case, one refusal (an item outside the audience) and the report path.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_received_api_pg.py -q`
Expected: FAIL with 404.

- [ ] **Step 3: Implement the router, `item_reports.py` and the CLI.** The masking and directive scan reuse the functions `src/corporate_memory/explicit_capture.py` applies to a captured statement. Import them; do not copy them. CLI output follows `cli/query_hints.py` for the not-found hint ("not an item you receive; `agnes memory items list`").

- [ ] **Step 4: Run the tests and the endpoint gates**

Run: `.venv/bin/pytest tests/db_pg/test_memory_received_api_pg.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app src cli tests docs/api-reference.md
git commit -m "feat(memory): what you receive, dismiss and restore an item, and report a problem as a signal"
```

### Task 14: The `/memory/items` page and the Library link

**Files:**
- Create: `web/pages/memory.items.json`
- Create: `web/src/routes/memory/items.tsx`, `web/src/features/received-memory/api.ts`, `web/src/features/received-memory/columns.tsx`
- Test: `web/src/routes/memory/items.test.tsx`, `tests/test_memory_items_shell.py`
- Modify: `app/web/router.py` and `app/web/templates/library.html` (the `/memory` destination shows "Items you receive (N)" linking `/memory/items` when `corporate_memory_v2` is on)

**The page:** `IndexPage` (`chrome: app`, `admin: false`, `guard: corporate_memory_v2`).
- `views`: *Used for you*, *Dismissed*.
- `search`; `facets`: *Domain*.
- Columns:
  - title;
  - statement (`ReadMore` for long text);
  - domain;
  - evidence: "Taught in N conversations" (spec row 7: a user sees why an item reached them).
- `rowActions`:
  - "Dismiss" (no confirm; the *Dismissed* view undoes it);
  - "Restore" (dismissed rows);
  - "Report a problem": a `DialogShell` with a note field. On 202 it toasts "Thanks — a reviewer will look at it."
- `intro`: one sentence: "These are the facts about your organisation that Agnes uses when it answers you."

- [ ] **Step 1: Write the shell test** (the canonical path answers 200 with the switch on and 404 with the switch off, which is the guard boundary; status codes only, never the shell's `id`) and the route test (dismiss calls the PUT and the row moves to *Dismissed*).

*SPA recipe: route and shell tests, basic coverage.*

- [ ] **Step 2: Implement, then run `.venv/bin/python scripts/list_web_routes.py --write`**

- [ ] **Step 3: Run the checks**

Run: `pnpm --dir web check && .venv/bin/pytest tests/test_memory_items_shell.py tests/test_web_pages_manifest.py -q`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add web app/web tests/test_memory_items_shell.py
git commit -m "feat(web): /memory/items lists the memory items you receive, with dismiss and report"
```

### Task 15: User docs (R9), glossary, changelog and the PR 3 gates

**Files:**
- Modify: `app/user_docs/corporate-memory.md`
- Modify: `app/documentation.py` (`FEATURE_GATES["corporate_memory_v2"]`, `GATED_PATHS` for `/memory/items` and `/admin/improvement`)
- Modify: `docs/corporate-memory-v2.md` (replace "There is no vote, no 'required' flag, no dismissal" with the dismissal rule)
- Modify: `GLOSSARY.md` (amend **Memory Item**: a person can dismiss an item for themselves)
- Create: `changelog.d/memory-items-for-users.md`

- [ ] **Step 1: Rewrite `app/user_docs/corporate-memory.md`.** Keep the title "Knowledge and memory" and its section and order. The body covers:
  - What corporate memory is: facts about the organisation, taught in conversations or captured with **Suggest for everyone**, reviewed before anyone receives them.
  - How a fact gets in. The person teaches it in a chat, chooses **Suggest for everyone** on the line, and a reviewer approves it. Nothing is applied without review unless the instance opts in.
  - Where to see what you receive: [Items you receive](/memory/items). Why an item reached you (its domain, and how many conversations taught it).
  - Dismissing an item: it applies to you only and can be undone.
  - Reporting a problem: it goes to a reviewer, not straight into the item.
  - For reviewers: [Improvement](/admin/improvement) (Review, Memory items, Conflicts, plus admin-only tabs), approve or edit or reject, open knowledge questions.
  - What you can't do: no votes, no "required" items.

  It uses `{{ brand }}`, links paths, and never says where on the screen a thing is. M2b's behaviour (R9), the improvement agent and what it proposes, is covered in the "How a fact gets in" part, so #3877 R9 settles here.

- [ ] **Step 2: Add the documentation gate.** `FEATURE_GATES["corporate_memory_v2"] = lambda: get_memory_config() is not None`. Do not put `requires: corporate_memory_v2` on the page: it also describes memory domains, which work without the switch. The gated paths are listed in `GATED_PATHS`, so the links are allowed only where the feature is on.

- [ ] **Step 3: Glossary.** Append to **Memory Item**'s definition: "A person can dismiss an item they receive; it then stops reaching them, and only them." The _Avoid_ list is unchanged.

- [ ] **Step 4: Changelog fragment** (`changelog.d/memory-items-for-users.md`)

```markdown
### Added
- **See and steer the memory items you receive (`/memory/items`, behind `corporate_memory_v2.enabled`, Postgres-only).** People see every organisation fact Agnes uses when it answers them, with how many conversations taught it. They can dismiss an item for themselves (it stops reaching their chats, `agnes pull` bundles and searches, and no one else's) and restore it, or report a problem, which goes to a reviewer as a correction. New routes under `/api/memory/received` and `agnes memory items list|dismiss|restore|report`. The user guide page on knowledge and memory is rewritten for the rebuilt memory.
```

- [ ] **Step 5: Gates**

```bash
source .venv/bin/activate
make update-openapi-snapshot && pnpm --dir web gen:api
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py tests/test_glossary*.py tests/test_web_pages_manifest.py -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" tests/test_api_response_typing_ratchet.py tests/test_api_design_rules.py tests/db_pg/test_data_migration.py tests/test_repository_registry.py tests/test_shared_app_contract.py -q
pnpm --dir web check
alembic heads
```

Expected: everything passes and there is one head.

- [ ] **Step 6: Commit, push, open the PR** (ready, `Refs #3837`, auto-fix and auto-merge armed). In the body, tick R9 on #3877 and name each test's exception.

```bash
git add app/user_docs app/documentation.py docs GLOSSARY.md changelog.d/memory-items-for-users.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "docs(memory): the user guide for rebuilt memory, dismissal in the glossary and reference doc"
```

---
## PR 4 — Re-checks, staleness, Loop health, Impact and the runbook

**Prerequisites: M4 and PR 2 are merged to `main`. Branch from that `main`.** Every name from M4 below is as M4's branch defines it on 2026-10-11. If M4's review renamed one, use the merged name.

### Task 16: Re-check configuration keys

**Files:**
- Modify: `app/instance_config.py` (`get_memory_config`, two bounds constants)
- Modify: `app/api/admin.py` (`_KNOWN_FIELDS["corporate_memory_v2"]`: two `int` entries with hints)
- Modify: `config/instance.yaml.example`, `docs/CONFIGURATION.md`
- Test: `tests/test_memory_config.py` (extend)

**Interfaces:**
- Produces two keys in `get_memory_config()` when memory is on:
  - `recheck_interval_days: int`, default `14`, clamped `0`–`365`. `0` means no scheduled re-checks; requested re-checks still run.
  - `stale_after_days: int`, default `90`, clamped `0`–`3650`. `0` means no staleness retirements.
- Produces the constants `MEMORY_RECHECK_INTERVAL_BOUNDS = (14, 0, 365)` and `MEMORY_STALE_AFTER_BOUNDS = (90, 0, 3650)`.

- [ ] **Step 1: Extend the config tests.** Add the two defaults to M4's `CHECK_DEFAULTS` dict (rename it `MEMORY_DEFAULTS`), and parametrize the clamps:

```python
@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("recheck_interval_days", -3, 0),
        ("recheck_interval_days", 999, 365),
        ("recheck_interval_days", "x", 14),
        ("stale_after_days", 0, 0),
        ("stale_after_days", 99999, 3650),
    ],
)
def test_recheck_keys_are_clamped(monkeypatch, key, raw, expected):
    _patch_config(monkeypatch, {"enabled": True, key: raw})
    assert get_memory_config()[key] == expected
```

*Extends the existing config test (basic coverage of two new keys, one boundary each).*

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_memory_config.py -q`
Expected: FAIL with `KeyError: 'recheck_interval_days'`.

- [ ] **Step 3: Implement.** Add the two `_clamped_int` reads beside M4's three. Example block for `config/instance.yaml.example`:

```yaml
#   recheck_interval_days: 14     # re-run each item's checks this often; 0 = only when asked
#   stale_after_days: 90          # propose retiring items unused and not re-verified this long; 0 = never
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/test_memory_config.py tests/test_admin_server_config*.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/instance_config.py app/api/admin.py config/instance.yaml.example docs/CONFIGURATION.md tests/test_memory_config.py
git commit -m "feat(memory): re-check interval and staleness settings"
```

### Task 17: Re-check schema, the repository methods and the scoring

**Files:**
- Create: `migrations/versions/<head+1>_memory_rechecks.py`
- Modify: `src/models/memory_checks.py` (`MemoryCheckEvaluation`: nullable `proposal_id`, `item_id`, `item_revision`, constraints; `MemoryCheckRun`: role `recheck`)
- Modify: `src/models/memory_items.py` (`MemoryItem.recheck_requested_at`, `MemoryItem.last_checked_at`)
- Modify: `src/repositories/memory_checks_pg.py`
- Modify: `src/repositories/memory_items_pg.py`
- Modify: `src/repositories/improvement_proposals_pg.py` (`EVIDENCE_KIND_RECHECK`)
- Modify: `src/corporate_memory/check_scoring.py` (`score_recheck`, the new reasons)
- Test: `tests/corporate_memory/test_check_scoring.py` (extend), `tests/db_pg/test_memory_checks_schema_pg.py` (extend)

**Interfaces:**
- Migration `<head+1>_memory_rechecks`:
  - `memory_check_evaluations.proposal_id` becomes nullable.
  - Add `item_id String NULL REFERENCES memory_items(id) ON DELETE CASCADE` and `item_revision Integer NULL`.
  - Replace `ck_memory_check_evaluations_trigger` with `trigger IN ('proposal', 'manual', 'recheck')`.
  - Add `ck_memory_check_evaluations_subject`: `(trigger = 'recheck' AND item_id IS NOT NULL AND proposal_id IS NULL) OR (trigger <> 'recheck' AND proposal_id IS NOT NULL AND item_id IS NULL)`.
  - Add the partial unique index `uq_memory_check_evaluations_running_item` on `(item_id) WHERE status = 'running' AND item_id IS NOT NULL`.
  - Replace `ck_memory_check_runs_role` with `role IN ('proposal', 'regression', 'recheck')`.
  - `memory_items` gains `recheck_requested_at timestamptz NULL` and `last_checked_at timestamptz NULL`.
  - Downgrade deletes the `recheck` evaluations first, then reverses each step.
- `memory_checks_repo()` gains:
  - `.open_recheck(*, item_id: str, item_revision: int, runs_per_arm: int, margin: float, leased_by: str, lease_seconds: int) -> dict`. It raises `IntegrityError` when one is already running.
  - `.latest_recheck(item_id: str) -> dict | None`.
  - `.stale_rechecks(*, idle_before: datetime) -> list[dict]`.
- These existing methods get `trigger <> 'recheck'` in their WHERE: `leasable_evaluations`, `stale_evaluations`, `running_evaluation`, `latest_evaluation`, `evaluation_count`. M4's proposal path then never sees a re-check row and never reads a `NULL` `proposal_id`.
- `memory_items_repo()` gains:
  - `.request_recheck(item_ids: Sequence[str]) -> int`: sets `recheck_requested_at = now()` on active items.
  - `.due_for_recheck(*, interval_days: int, limit: int, now: datetime) -> list[dict]`: rows `{id, revision, audience, requested}`.
  - `.mark_checked(item_id: str, *, verification: str | None, now: datetime) -> None`: sets `last_checked_at = now` and clears `recheck_requested_at`. It sets `verification` only when not `None`.
  - `.stale_candidates(*, stale_after_days: int, limit: int, now: datetime) -> list[dict]`.
- `improvement_proposals_pg.EVIDENCE_KIND_RECHECK = "recheck"` is added to `EVIDENCE_KINDS`. `with_live_evidence` and `_refresh_support` exclude it the way they exclude `withdrawal`: a failing re-check is never support for a revision.
- `check_scoring.score_recheck(results: Sequence[ArmResult]) -> RecheckVerdict`, with `RecheckVerdict(status: Literal["passing", "failing", "flaky", "unverified"], reason: str, failing_check_ids: tuple[str, ...], rate: float | None)`. `REASONS` gains `recheck_passed`, `recheck_failed`, `recheck_flaky` and `incomplete` (already present).

**The due query** (`due_for_recheck`):

```python
sql = sa.text(
    "SELECT i.id, i.current_revision AS revision, r.audience, i.recheck_requested_at IS NOT NULL AS requested "
    "FROM memory_items i JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision "
    "WHERE i.status = 'active' "
    "AND EXISTS (SELECT 1 FROM memory_checks c WHERE c.item_id = i.id AND c.status = 'active') "
    "AND (i.recheck_requested_at IS NOT NULL OR (:interval > 0 AND "
    "COALESCE(i.last_checked_at, i.updated_at) < :now - make_interval(days => :interval))) "
    "ORDER BY (i.recheck_requested_at IS NULL), COALESCE(i.last_checked_at, i.updated_at), i.id LIMIT :limit"
)
```

**The stale query** (`stale_candidates`): active items with `updated_at < now − N days`, no `memory_item_usage.first_seen_at ≥ now − N days`, no `memory_check_evaluations` with `trigger = 'recheck'`, `status = 'verified'` and `finished_at ≥ now − N days`, and no open `retire` proposal for the item. Ordered by `updated_at`, limited.

- [ ] **Step 1: Write the scoring tests**

```python
from src.corporate_memory.check_scoring import ARM_BASELINE, ArmResult, score_recheck


def _run(check_id, passes, attempts, errors=0, expected=3):
    return ArmResult(check_id, "recheck", ARM_BASELINE, passes, attempts, errors, expected)


def test_all_checks_passing_is_passing():
    assert score_recheck([_run("c1", 3, 3), _run("c2", 3, 3)]).status == "passing"


def test_a_check_with_no_passes_is_failing_and_named():
    verdict = score_recheck([_run("c1", 3, 3), _run("c2", 0, 3)])
    assert (verdict.status, verdict.failing_check_ids) == ("failing", ("c2",))


def test_some_passes_is_flaky_not_failing():
    assert score_recheck([_run("c1", 1, 3)]).status == "flaky"


def test_an_errored_or_incomplete_run_is_unverified_whatever_else_passed():
    assert score_recheck([_run("c1", 0, 2, errors=1)]).status == "unverified"
    assert score_recheck([_run("c1", 0, 2)]).reason == "incomplete"


def test_no_runs_is_unverified():
    assert score_recheck([]).reason == "no_checks"
```

*Exception 3: non-obvious scoring logic. The errored case is Review Focus 2 at the scoring layer.*

In `tests/db_pg/test_memory_checks_schema_pg.py`, add one test: inserting a `recheck` evaluation with a `proposal_id` violates `ck_memory_check_evaluations_subject`, and a second running re-check for one item violates the unique index. *Exception 3: a migration's constraints.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/corporate_memory/test_check_scoring.py tests/db_pg/test_memory_checks_schema_pg.py -q`
Expected: FAIL with `ImportError: score_recheck`.

- [ ] **Step 3: Implement `score_recheck`**

```python
@dataclass(frozen=True)
class RecheckVerdict:
    status: str
    reason: str
    failing_check_ids: tuple[str, ...]
    rate: float | None


def score_recheck(results: Sequence[ArmResult]) -> RecheckVerdict:
    if not results:
        return RecheckVerdict("unverified", "no_checks", (), None)
    if any(r.errors > 0 for r in results):
        return RecheckVerdict("unverified", "error", (), None)
    if any(r.attempts < r.expected for r in results):
        return RecheckVerdict("unverified", "incomplete", (), None)
    rate = sum(_rate(r) for r in results) / len(results)
    failing = tuple(sorted(r.check_id for r in results if run_verdict(r.passes, r.attempts, 0) == "fail"))
    if failing:
        return RecheckVerdict("failing", "recheck_failed", failing, rate)
    if all(run_verdict(r.passes, r.attempts, 0) == "pass" for r in results):
        return RecheckVerdict("passing", "recheck_passed", (), rate)
    return RecheckVerdict("flaky", "recheck_flaky", (), rate)
```

Then write the migration, the model changes and the repository methods above.

- [ ] **Step 4: Run the tests and the migration gates**

Run: `.venv/bin/pytest tests/corporate_memory/test_check_scoring.py tests/db_pg/test_memory_checks_schema_pg.py tests/db_pg/test_memory_checks_repo_pg.py tests/db_pg/test_memory_check_runner_pg.py tests/db_pg/test_data_migration.py -q`
Expected: PASS. M4's runner tests stay green, which proves the trigger filters keep re-checks out of the proposal path. Then run `alembic heads` and expect one head.

- [ ] **Step 5: Commit**

```bash
git add migrations src tests
git commit -m "feat(memory): re-check evaluations on items, the due and stale queries, and re-check scoring"
```

### Task 18: The re-check runner, its job, and the two request hooks

**Files:**
- Create: `src/corporate_memory/recheck_runner.py`
- Modify: `src/corporate_memory/check_runner.py`. `_run_attempt` takes `proposal_id: str | None`; a baseline attempt with `None` registers `proposal_ids=[]`, as baseline attempts already do. No other behaviour change.
- Modify: `src/corporate_memory/checks.py` (`request_item_rechecks`)
- Modify: `src/corporate_memory/withdrawal.py` (call it for `recheck_items`), `src/corporate_memory/external_kb.py` (report `rechecks_requested`)
- Modify: `src/corporate_memory/review.py` (an edited approval requests a re-check)
- Create: `app/worker/kinds_memory_rechecks.py`; modify `app/worker/kinds.py` and `app/worker/registry.py`
- Modify: `services/scheduler/__main__.py` (an hourly `corporate-memory-recheck` row whenever `use_pg()`)
- Test: `tests/db_pg/test_memory_recheck_runner_pg.py`, `tests/test_scheduler_corporate_memory_recheck.py`

**Interfaces:**
- Consumes from M4:
  - `check_runner._run_attempt(executor, check, run, ordinal, arm, proposal_id)`;
  - `CHECK_RUN_LOCK`, `LEASE_SECONDS`, `ATTEMPT_TIMEOUT_S`, `_room_for_an_attempt`, `_counts_as_error`, `_knowledge_fingerprint`, `_session_cost`, `RUN_IN_PROGRESS`, `MAX_ERRORS_PER_POSITION`, `RESULT_STATUSES`;
  - `check_budget.budget_left(config)`;
  - `memory_checks_repo().ensure_run / attempts_for_run / close_run / close_evaluation / lease_evaluation / release_evaluation / exclusive / active_checks_for_items`;
  - `app.chat.check_executor.ChatTurnExecutor`.
- Produces: `run_rechecks(*, executor, deadline: float, owner: str | None = None, now: datetime | None = None) -> dict`. It holds `CHECK_RUN_LOCK`, so it never overlaps proposal evaluations, which share the runner identity, chat cap and budget. It returns stats `{"due", "checked", "passing", "failing", "flaky", "unverified", "not_checkable", "stale_retire_proposals", "update_proposals"}`, or `{"status": "skipped", ...}`.
- Produces: `request_item_rechecks(item_ids: Sequence[str]) -> dict` → `{"status": "requested", "item_ids": [...], "count": n}`, or `{"status": "skipped", "reason": ...}` when memory is off or on DuckDB.
- Produces job kind `corporate-memory-recheck`, budget `RECHECK_TICK_BUDGET_SECONDS = 780`. It registers only on processes that have a `ChatManager`, like M4's check job. The scheduler row runs every 3600 s whenever the backend is Postgres. The job reads `get_memory_config()` itself and returns `skipped` when memory is off, so turning memory on needs no scheduler restart for re-checks.
- Constants: `MAX_ITEMS_PER_TICK = 3`, `MAX_RECHECK_CHECKS = 2`, `MAX_STALE_PROPOSALS_PER_TICK = 10`, `RECHECK_ACTOR = "memory-recheck"`.

**One item, in order** (`_recheck_item`):
1. The current revision's audience is not `all`. Call `mark_checked(item, verification=None)`, write one `unverified` / `audience_not_checkable` evaluation, but only if `latest_recheck(item)` is not already that reason at this revision, and return `not_checkable`. Nothing runs (Review Focus 3).
2. Load the item's active checks, up to `MAX_RECHECK_CHECKS`. If there are none, call `mark_checked(item, verification=None)` and return.
3. If `budget_left(config) <= 0` or `executor.chat_cap_reached()`, stop the tick. No evaluation is opened and the item stays due.
4. `open_recheck(...)`. On `IntegrityError`, skip: another worker holds it.
5. For each check, call `ensure_run(evaluation_id, check_id, arm="baseline", role="recheck", overlay=None)`. Then for each ordinal in `range(k)`, loop as M4's `_execute` does:
   - before each attempt, hold the lease and check room, budget and that the item is still active at the same revision;
   - when the item changed, close the evaluation `abandoned` / `decided`;
   - call `_run_attempt(executor, check, run, ordinal, "baseline", None)`;
   - stop on `MAX_ERRORS_PER_POSITION`; treat `_BUDGET` as exhausted.
6. Close each run as M4's `_close` does, then `score_recheck`.
7. Act on the verdict:
   - **passing:** close the evaluation `verified` / `recheck_passed` and call `mark_checked(item, verification="verified")`.
   - **failing:** close it `unverified` / `recheck_failed` and call `mark_checked(item, verification="failing")`. If `has_open_for_target(target_id=item, action="update")` is false, create an `update` proposal:
     - payload: the current title, statement, entities, audience and domains, `conflict_item_ids=[]`, and `reason="its memory check stopped passing: <question>"`;
     - `created_by=RECHECK_ACTOR`, with directive findings from the current statement;
     - evidence: `[{"evidence_kind": "recheck", "source": "memory_check", "thread_id": <evaluation id>, "statement": <failing check question>, "evidence_quote": "<passes>/<k> passes; expected: <must_contain>"}]`.

     It stays `unverified` and is never sent to `request_memory_checks`: re-checking an unchanged statement would only fail again.
   - **flaky:** close it `unverified` / `recheck_flaky`, then `mark_checked(item, verification=None)`.
   - **unverified** (error, incomplete, budget, cap): close it `unverified` with the reason, and **do not** call `mark_checked`. The item stays due, and its request flag is kept (Review Focus 2).

**Each tick:** sweep stale re-check evaluations (`stale_rechecks`, which are closed `unverified` / `stale` and left due), propose stale retirements, then work through `due_for_recheck(limit=MAX_ITEMS_PER_TICK)` until the deadline.
- **Stale retirement:** for each of `stale_candidates(stale_after_days, MAX_STALE_PROPOSALS_PER_TICK)`, create a `retire` proposal with `reason="not used and not re-verified in <N> days"` and no evidence, `created_by=RECHECK_ACTOR`.
- It is skipped when `stale_after_days == 0`.
- It is never automatic, because `auto` never applies `retire` (spec §5.5).

**The hooks:**
- `withdrawal.withdraw_evidence`: in its `finally`, after `request_memory_checks`, add `out["rechecks"] = request_item_rechecks(out["recheck_items"])`.
- `external_kb.sync_kai_memory`: add `rechecks_requested` to its result counts. This settles #3962's `recheck_items` follow-up.
- `review.decide`: when a proposal whose latest non-re-check evaluation is `verified` is applied **and** `statement` is not in `payload["edited_fields"]`, set the item's `verification` to `verified` in the same transaction. When the statement was edited, set it to `unverified`, because the evaluation tested other text. It becomes `verified` only after a passing re-check of that revision. M4 leaves the column at its default, so without this *Memory items* would show every item as unverified until its first re-check. Add `test_an_edited_approval_is_not_marked_verified` to `tests/db_pg/test_memory_recheck_runner_pg.py` (*exception 3: the fail-closed rule for verification*).
- `review.decide`: after a successful approval whose `payload["edited_fields"]` contains `statement`, for `create`, `update` or `resolve_conflict` with an item, call `request_item_rechecks([item_id])` outside the transaction. Spec row 29: the adopted checks verified the unedited text, and this runs them against the edit within the hour instead of within `recheck_interval_days`.

- [ ] **Step 1: Write the runner tests**

Use `tests/db_pg/_memory_check_util.py` from M4: `RecordedTurnExecutor(marker, right, wrong)` and `MemoryWorld`. Add `world.adopted_item(statement, checks=[...], audience="all")`, which creates an item and adopts checks through `memory_checks_repo().create_check(item_id=…)`.

```python
def test_a_failing_check_opens_one_update_proposal_with_the_run_as_evidence(world):
    item = world.adopted_item("bench is the is_bench flag", checks=[world.check(must_contain=["is_bench"])])
    world.request(item)
    stats = run_rechecks(executor=RecordedTurnExecutor(marker=None, right="", wrong="zero billable hours"), deadline=world.deadline())
    assert stats["failing"] == 1 and stats["update_proposals"] == 1
    proposal = world.open_proposals(target_id=item["id"])[0]
    assert proposal["action"] == "update" and proposal["evidence"][0]["evidence_kind"] == "recheck"
    assert memory_items_repo().get(item["id"])["verification"] == "failing"
    run_rechecks(executor=RecordedTurnExecutor(marker=None, right="", wrong="zero billable hours"), deadline=world.deadline())
    assert len(world.open_proposals(target_id=item["id"])) == 1


def test_a_passing_recheck_marks_the_item_verified_and_not_due(world):
    item = world.adopted_item("bench is the is_bench flag", checks=[world.check(must_contain=["is_bench"])])
    world.request(item)
    run_rechecks(executor=RecordedTurnExecutor(marker=None, right="uses is_bench", wrong=""), deadline=world.deadline())
    assert memory_items_repo().get(item["id"])["verification"] == "verified"
    assert memory_items_repo().due_for_recheck(interval_days=14, limit=5, now=world.now()) == []


def test_an_errored_recheck_opens_nothing_and_stays_due(world):
    item = world.adopted_item("bench is the is_bench flag", checks=[world.check(must_contain=["is_bench"])])
    world.request(item)
    run_rechecks(executor=world.erroring_executor(), deadline=world.deadline())
    assert world.open_proposals(target_id=item["id"]) == []
    assert memory_items_repo().get(item["id"])["verification"] != "failing"
    assert [r["id"] for r in memory_items_repo().due_for_recheck(interval_days=14, limit=5, now=world.now())] == [item["id"]]


def test_a_group_item_is_never_rechecked(world):
    item = world.adopted_item("payroll closes on the 25th", checks=[world.check(must_contain=["25th"])], audience="group:Finance")
    world.request(item)
    executor = RecordedTurnExecutor(marker=None, right="", wrong="")
    stats = run_rechecks(executor=executor, deadline=world.deadline())
    assert stats["not_checkable"] == 1 and executor.calls == 0


def test_a_zero_budget_runs_nothing(world, monkeypatch):
    world.set_memory_config(check_daily_budget_usd=0.0)
    item = world.adopted_item("bench is the is_bench flag", checks=[world.check(must_contain=["is_bench"])])
    world.request(item)
    executor = RecordedTurnExecutor(marker=None, right="", wrong="")
    run_rechecks(executor=executor, deadline=world.deadline())
    assert executor.calls == 0


def test_an_unused_unverified_item_is_proposed_for_retirement_once(world):
    item = world.adopted_item("old rule", checks=[], updated_days_ago=120)
    run_rechecks(executor=RecordedTurnExecutor(marker=None, right="", wrong=""), deadline=world.deadline())
    run_rechecks(executor=RecordedTurnExecutor(marker=None, right="", wrong=""), deadline=world.deadline())
    retires = [p for p in world.open_proposals(target_id=item["id"]) if p["action"] == "retire"]
    assert len(retires) == 1


def test_a_kai_withdrawal_requests_a_recheck(world):
    item = world.item_supported_by_two_kai_notes()
    withdraw_evidence([world.kai_signal(0)])
    assert memory_items_repo().get(item["id"])["recheck_requested_at"] is not None
```

*Basic coverage of the new job (main case, refusal by budget, boundary of the group audience). Exception 3 for the stale query and the error path; the error and group tests pin Review Focus 2 and 3. The withdrawal test pins the #3962 hand-off.*

Scheduler test (`tests/test_scheduler_corporate_memory_recheck.py`, following M4's `test_scheduler_corporate_memory_check.py`): with memory **off** and the backend Postgres, the row is still registered. That is the boundary that makes "no restart" true.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_recheck_runner_pg.py tests/test_scheduler_corporate_memory_recheck.py -q`
Expected: FAIL with `ModuleNotFoundError: src.corporate_memory.recheck_runner`.

- [ ] **Step 3: Implement `recheck_runner.py`**, following the order above. The top-level function:

```python
def run_rechecks(*, executor, deadline: float, owner: str | None = None, now: datetime | None = None) -> dict:
    config = get_memory_config()
    if config is None:
        return {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
    try:
        checks = memory_checks_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires the Postgres app-state backend"}
    with checks.exclusive(CHECK_RUN_LOCK) as held:
        if not held:
            return dict(RUN_IN_PROGRESS)
        return _tick(config, executor=executor, deadline=deadline, owner=owner or uuid.uuid4().hex, moment=now or datetime.now(UTC))
```

Then `app/worker/kinds_memory_rechecks.py`, a copy of the shape of M4's `kinds_memory_checks.py`: `_require_postgres`, `_chat_runtime`, building a `ChatTurnExecutor` and calling `run_rechecks(deadline=time.monotonic() + RECHECK_TICK_BUDGET_SECONDS)`. Register it in `kinds.py` and `registry.py` next to `corporate-memory-check`, then add the scheduler row.

- [ ] **Step 4: Run the tests, plus M4's runner suite**

Run: `.venv/bin/pytest tests/db_pg/test_memory_recheck_runner_pg.py tests/test_scheduler_corporate_memory_recheck.py tests/db_pg/test_memory_check_runner_pg.py tests/test_memory_check_job.py tests/test_jobs_api.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src app/worker services/scheduler tests
git commit -m "feat(memory): scheduled re-checks of memory items, staleness retirements, and re-check requests"
```

### Task 19: The pipeline and Impact APIs

**Files:**
- Create: `src/corporate_memory/loop_health.py`, `src/corporate_memory/impact.py`
- Modify: `src/repositories/llm_calls_pg.py` (`cost_summary(..., workload: str | None = None)`)
- Modify: `app/api/memory.py` (`GET /api/memory/pipeline`, `GET /api/memory/impact`)
- Modify: `cli/commands/memory_admin.py` (`agnes admin memory pipeline [--days 7] [--json]`, `agnes admin memory impact [--days 14] [--json]`)
- Modify: `src/audit_posture.py`, triple-surface `_EXEMPT`, `docs/api-reference.md`, the endpoint smoke and parity sweeps
- Test: `tests/db_pg/test_memory_impact_pg.py`, `tests/db_pg/test_memory_pipeline_pg.py`

**Interfaces:**
- `GET /api/memory/pipeline?days=7` (1–90) → `PipelineOut`, `require_admin`, `501` on DuckDB. Fields:
  - `stages: list[StageOut]`, one per job kind: `session-facets`, `corporate-memory-improve`, `corporate-memory-check`, `corporate-memory-recheck`. Each `StageOut` has `kind`, `counts` (`jobs_repo().counts_by_kind`) and `recent` (the last 10 `jobs_repo().list(kind=…)` rows: `status`, `created_at`, `finished_at`, and a `summary` of the job's result dict keeping only `int` and `str` values).
  - `cost: list[CostRowOut]`: `purpose`, `calls`, `cost_usd` from `cost_summary(since, by="purpose", workload="corporate_memory")`, plus `check_budget_usd` and `check_spent_today_usd`.
  - `signals: SignalVolumeOut`: counts by kind and by origin in the window.
  - `judgement: list[JudgementRowOut]`: per evidence `signal_kind`, among memory proposals decided in the window, the counts `approved_as_is` (`edited_fields` empty or absent), `approved_edited` and `rejected`, and `open` (created in the window, still open).
  - `embeddings: EmbeddingsOut`: `available` from `src.ingest.embeddings.embedding_available()`, and `fallback = "lexical"` when not. This is criterion 8's "says so in the pipeline view".
  - `kai: KaiOut`: active and withdrawn `external_kb` signals.
- `GET /api/memory/impact?days=14` (1–90) → `ImpactOut`, `require_admin`, `501` on DuckDB. Built by `compute_impact(days: int, now: datetime) -> dict`:
  - `proposals_created` (memory, created in the window), `proposals_open`, `share_approved` (applied ÷ decided, among those created in the window; `None` when none are decided);
  - `share_verified` (proposals with a `verified` non-re-check evaluation ÷ proposals with any finished non-re-check evaluation, in the window; `None` when none);
  - `items_delivered` (distinct items with `delivered` usage first seen in the window);
  - `conversations_attributed` (distinct chat conversations with any usage, whose facets' `conversation_end` falls in the window) and `attributed_success_rate` (`task_succeeded` share among those with facets);
  - `comparison`: `basis` is `same_topics` when an active topic run exists, else `all_conversations`. It also carries `unattributed_conversations` and `unattributed_success_rate`. On `same_topics` the unattributed set is limited to topics that contain at least one attributed conversation;
  - `topics: list[TopicImpactOut]`: `topic_id`, `name`, `attributed`, `attributed_succeeded`, `unattributed`, `unattributed_succeeded`, ordered by `attributed` descending, at most 20;
  - `corpus: "chat"` (ruling 7).

**`compute_impact`, the conversation part:**

```python
CONVERSATIONS = sa.text(
    "SELECT f.source, f.thread_id, f.task_succeeded, a.topic_id, "
    "EXISTS (SELECT 1 FROM memory_item_usage u WHERE u.source = f.source AND u.thread_id = f.thread_id) AS attributed "
    "FROM session_facets f "
    "LEFT JOIN session_topic_assignments a ON a.run_id = :run_id AND a.source = f.source AND a.thread_id = f.thread_id "
    "WHERE f.source = 'chat' AND f.conversation_end >= :since AND f.conversation_end < :until"
)


def _rate(rows: list[dict]) -> float | None:
    return sum(1 for r in rows if r["task_succeeded"]) / len(rows) if rows else None


def _comparison(rows: list[dict], has_topics: bool) -> dict:
    attributed = [r for r in rows if r["attributed"]]
    if has_topics:
        topics = {r["topic_id"] for r in attributed if r["topic_id"] is not None}
        others = [r for r in rows if not r["attributed"] and r["topic_id"] in topics]
        basis = "same_topics"
    else:
        others = [r for r in rows if not r["attributed"]]
        basis = "all_conversations"
    return {"basis": basis, "unattributed_conversations": len(others), "unattributed_success_rate": _rate(others)}
```

`run_id` comes from `session_topics_repo().active_run()`. With no active run, `run_id` is `None`, the join matches nothing, and `has_topics` is `False`.

- [ ] **Step 1: Write the tests**

```python
def test_impact_compares_attributed_conversations_with_their_topics(impact_world):
    w = impact_world
    run = w.topic_run(topics={1: "bench questions", 2: "returns"})
    w.conversation("c1", topic=1, succeeded=True, used_item=True)
    w.conversation("c2", topic=1, succeeded=False, used_item=False)
    w.conversation("c3", topic=1, succeeded=True, used_item=False)
    w.conversation("c4", topic=2, succeeded=False, used_item=False)
    body = compute_impact(days=14, now=w.now())
    assert body["conversations_attributed"] == 1 and body["attributed_success_rate"] == 1.0
    assert body["comparison"] == {"basis": "same_topics", "unattributed_conversations": 2, "unattributed_success_rate": 0.5}


def test_without_topics_impact_falls_back_to_all_conversations(impact_world):
    w = impact_world
    w.conversation("c1", topic=None, succeeded=True, used_item=True)
    w.conversation("c2", topic=None, succeeded=False, used_item=False)
    assert compute_impact(days=14, now=w.now())["comparison"]["basis"] == "all_conversations"


def test_share_approved_counts_only_decided_proposals(impact_world):
    w = impact_world
    w.proposal(status="applied")
    w.proposal(status="rejected")
    w.proposal(status="unverified")
    body = compute_impact(days=14, now=w.now())
    assert (body["proposals_created"], body["proposals_open"], body["share_approved"]) == (3, 1, 0.5)
```

```python
def test_pipeline_reports_judgement_by_signal_kind(pipeline_world):
    w = pipeline_world
    w.decided("user_taught", status="applied", edited_fields=[])
    w.decided("user_taught", status="applied", edited_fields=["statement"])
    w.decided("user_corrected", status="rejected")
    rows = {r["signal_kind"]: r for r in pipeline(days=7, now=w.now())["judgement"]}
    assert (rows["user_taught"]["approved_as_is"], rows["user_taught"]["approved_edited"]) == (1, 1)
    assert rows["user_corrected"]["rejected"] == 1


def test_a_non_admin_cannot_read_the_pipeline(pipeline_client):
    client, world = pipeline_client
    assert client.get("/api/memory/pipeline", headers=world.headers("fin1")).status_code == 403
```

*Exception 3: the impact comparison and the judgement query are non-obvious SQL and logic that running the product does not check. The 403 is the refusal for basic coverage.*

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_impact_pg.py tests/db_pg/test_memory_pipeline_pg.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement both modules, the routes and the CLI.** Route docstrings:
  - Pipeline: "Corporate memory's loop health for the last `days` days: runs per stage, cost per purpose, signal volume, how reviewers judged each signal kind, and whether embeddings or the lexical fallback are in use. Admin only."
  - Impact: "Corporate memory's impact on chat conversations in the last `days` days: proposals created and approved, the share verified by memory checks, items delivered, and conversations that used an item with their success rate beside comparable conversations without one. Admin only."

- [ ] **Step 4: Run the tests and gates**

Run: `.venv/bin/pytest tests/db_pg/test_memory_impact_pg.py tests/db_pg/test_memory_pipeline_pg.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" tests/test_api_response_typing_ratchet.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src app/api/memory.py cli tests docs/api-reference.md src/audit_posture.py
git commit -m "feat(memory): loop health and impact read surfaces for the improvement page"
```

### Task 20: The Loop health and Impact tabs

**Files:**
- Create: `web/pages/admin.improvement.health.json`, `web/pages/admin.improvement.impact.json` (`"admin": true`, `guard: corporate_memory_v2`, `section_tabs: true`)
- Create: `web/src/routes/admin/improvement/health.tsx`, `web/src/routes/admin/improvement/impact.tsx`
- Modify: `web/src/features/improvement/api.ts` (`pipeline(days)`, `impact(days)`)
- Modify: `app/web/admin_nav.py` (two more tabs, `when: is_admin`)
- Test: `web/src/routes/admin/improvement/health.test.tsx`, `impact.test.tsx`

**Loop health:** `IndexPage` in sections mode.
- `intro`: a `FactStrip` with signals this week, proposals open, checks spent today out of the budget, and embeddings ("on" / "lexical fallback").
- `display`: `DisplayMenu` with the window (7, 14, 30 days) as `?days=`.
- Sections:
  - *Runs*: one row per stage, with last status, last finished and the counts;
  - *Cost*: purpose, calls, USD;
  - *Signals*: kind, count;
  - *Reviewer judgement*: signal kind, approved as-is, approved with edits, rejected, open, plus the approval share;
  - *Kai notes*: active, withdrawn.

**Impact:** `IndexPage` in sections mode.
- `intro`: a `FactStrip` with proposals created, share approved, share verified, items delivered and conversations that used an item. Shares are rendered as percentages, and `None` as "—".
- `notice`: a `Note` stating the comparison basis ("compared with conversations in the same topics" or "topic clustering is off; compared with all chat conversations").
- `display`: window as `?days=`, default 14.
- Section *Success by topic*: topic, with an item (n, succeeded %), without one (n, succeeded %).

- [ ] **Step 1: Write the route tests** (Impact renders the five facts from a mocked response; Health renders the judgement table).
- [ ] **Step 2: Implement; run `.venv/bin/python scripts/list_web_routes.py --write`.**
- [ ] **Step 3: Run `pnpm --dir web check`.** Expected: PASS.
- [ ] **Step 4: Commit**

```bash
git add web app/web/admin_nav.py
git commit -m "feat(web): loop health and impact tabs on /admin/improvement"
```

### Task 21: Runbook, glossary, docs, changelog, C4 and the PR 4 gates

**Files:**
- Modify: `docs/corporate-memory-v2.md` (sections "Re-checks and staleness (M6)", "Loop health and Impact (M6)" and "Enabling corporate memory on an instance": the runbook below, verbatim)
- Modify: `app/user_docs/corporate-memory.md` (one paragraph for reviewers: re-checks and stale items reach *Review* as proposals)
- Modify: `GLOSSARY.md` (**Memory Re-check**)
- Modify: `docs/c4/` and the generated figures (the re-check job component and its relationships)
- Create: `changelog.d/memory-rechecks-and-impact.md`

- [ ] **Step 1: Glossary**

```markdown
**Memory Re-check**:
A memory item's own memory checks run again on a schedule against what agents receive today, to show the item is still true and still changes the answer. A check that stops passing opens an improvement proposal to update the item; it never changes the item by itself.
_Avoid_: Re-verification, revalidation, health check
```

Edge cases to test before adding it:
- A re-check that errored: it is not a verdict, so the item is "not re-checked", not "failing".
- An item addressed to one group: not re-checked, because the runner cannot act as the group.
- A re-check versus the proposal's first memory check: the first compares with and without the change; a re-check runs only with the item, as delivered.

- [ ] **Step 2: The reference doc and the runbook.** Copy the *Rollout runbook* section of this plan into `docs/corporate-memory-v2.md` → "Enabling corporate memory on an instance". Keep the instance names as `<instance>`.

- [ ] **Step 3: Changelog fragment** (`changelog.d/memory-rechecks-and-impact.md`)

```markdown
### Added
- **Re-checks, staleness and impact for rebuilt corporate memory (behind `corporate_memory_v2.enabled`, Postgres-only).** Each memory item's checks are run again every `corporate_memory_v2.recheck_interval_days` (default 14) within the existing daily check budget, and straight away after a reviewer edits a statement before approving it or a supporting Kai note is withdrawn. A check that stops passing opens a proposal to update the item, with the failing run as evidence. Items nobody used and nothing re-verified for `stale_after_days` (default 90) are proposed for retirement. The improvement page gains *Loop health* (runs, cost, signal volume, how reviewers judged each kind of signal, and whether the lexical fallback is in use) and *Impact* (proposals created and approved, the share verified, items delivered, and the success rate of chat conversations that used an item beside comparable ones that did not), also at `GET /api/memory/pipeline`, `GET /api/memory/impact` and `agnes admin memory pipeline|impact`.
```

- [ ] **Step 4: Gates**

```bash
source .venv/bin/activate
make update-openapi-snapshot && pnpm --dir web gen:api
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py tests/test_glossary*.py tests/test_c4*.py tests/test_web_pages_manifest.py -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py "tests/db_pg/test_endpoints_smoke.py::test_every_route_is_covered_or_excluded" tests/test_api_response_typing_ratchet.py tests/test_api_design_rules.py tests/db_pg/test_data_migration.py tests/test_repository_registry.py tests/test_shared_app_contract.py tests/db_pg/test_memory_delivery_slice_pg.py -q
pnpm --dir web check
alembic heads
```

Expected: everything passes and there is one head.

- [ ] **Step 5: Commit, push, open the PR** (ready, `Refs #3837`, auto-fix and auto-merge armed). In the body: tick #3962's `recheck_items` item, name each test's exception, and state that criterion 7 is met by the rollout two weeks after the pilot is enabled.

```bash
git add docs app/user_docs GLOSSARY.md changelog.d/memory-rechecks-and-impact.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "docs(memory): re-checks, loop health, impact and the enablement runbook"
```

---

## Rollout runbook (operator work, not code)

Enabling an instance is an admin action on that instance: settings in `/admin/server-config` (or `agnes admin config`), plus the operator steps named below. No Terraform, Secret Manager entry or fleet `tfvars` change is involved. Run it on the development instance first, then on the pilot.

### Before you start

1. **The image carries M6**, meaning PR 4 is merged and the instance's release channel has a build after it. Check `/admin/server-config`: the `corporate_memory_v2` section lists `recheck_interval_days`.
2. **The app-state backend is Postgres.** On DuckDB every memory route answers `501 requires_postgres_backend` and nothing runs.
3. **The image is the `-rich` one** (the `agnes[embeddings]` extra) if you want topic comparison on *Impact* and embedding retrieval for the improvement agent. Without it, memory works with the lexical fallback, *Loop health* says so, and *Impact* compares with all chat conversations.
4. **An LLM is configured** for structured extraction (the instance's `ai` settings), and the chat provider works, because memory checks run as real chat turns.
5. **Estimate the backfill.** Turning memory on re-extracts the corpus once at signals prompt version 3 (spec §5.1). Open `/admin/session-analysis` and read the backfill estimate (#2541) for the selected version before turning the switch on.

### Settings to turn on

| Setting (`instance.yaml` path) | Switch name | Value | Why |
|---|---|---|---|
| `session_analysis.enabled` | `session_analysis` | `true` | Memory needs session analysis (spec §8.2). |
| `session_analysis.model` | — | a small structured-extraction model id | One call per conversation; blank means the instance's frontier model. |
| `session_analysis.clustering.enabled` | `session_analysis_clustering` | `true` (`-rich` image only) | Topics for *Impact*'s same-topic comparison. |
| `corporate_memory_v2.enabled` | `corporate_memory_v2` | `true` | The rebuilt memory: signals, proposals, checks, delivery, re-checks. |
| `corporate_memory_v2.approval_policy` | — | `review` | Every proposal waits for a person during the pilot (spec row 2). |
| `corporate_memory_v2.min_distinct_users` | — | `2` | Only matters under `auto`. |
| `corporate_memory_v2.check_daily_budget_usd` | — | `5` | Spec row 26. |
| `corporate_memory_v2.check_runs_per_arm` | — | `3` | Spec row 26. |
| `corporate_memory_v2.check_margin` | — | `0.5` | Spec row 26. |
| `corporate_memory_v2.recheck_interval_days` | — | `14` | M6 default. |
| `corporate_memory_v2.stale_after_days` | — | `90` | M6 default; a two-week pilot never reaches it. |
| `corporate_memory_v2.trust_upstream_approval` | `memory_trust_upstream_approval` | `false` | Kai's approval does not count as review by default (spec row 9). |
| `semantic_layer.annotations_enabled` | `semantic_annotations` | `true` | Source-gap proposals can be applied as semantic annotations (spec §5.10). |
| `features.chat_user_memory` | `chat_user_memory` | `true` | **Suggest for everyone** on the chat line needs a personal notebook (spec row 19). |
| `chat.daily_anthropic_spend_usd` | — | ≥ `check_daily_budget_usd` (default `20` is fine) | The check runner is bound by it too (spec row 34). |

### Operator steps after the settings

1. **Restart the scheduler process once.** The settings themselves are live: every request and every job reads them on each call. What is not live is the scheduler's own job list, which it builds at start-up. Two rows are added there only when their feature is on at that moment:
   - `session-facets`: session analysis. `config/instance.yaml.example` documents this under `session_analysis.interval`.
   - `corporate-memory-check`: M4's memory checks, every 10 minutes.

   Without a restart, those two jobs never run on schedule. The `corporate-memory-improve` job is enqueued by session analysis and capture, not by a schedule row. The `corporate-memory-recheck` row is registered whenever the backend is Postgres and reads the switch itself, so it needs no restart.

   **Verify they started:** open `/admin/improvement/health` → *Runs*, or run `agnes admin memory pipeline --json`. Within an hour `session-facets` has a recent run, and within 10 minutes `corporate-memory-check` does. If a restart is not possible right away, "Run now" on `/admin/session-analysis` starts one session-analysis pass, but the checks still wait for the restart.
2. **Create memory domains** in `/admin/corporate-memory`. At least one is shared with **Everyone**, because a memory check runs only on everyone-addressed proposals and sees everyone's domains (spec rows 21 and 32). Share the group domains with their groups.
3. **Name curators** in `/admin/access`: grant `memory_domain_curation` on a domain to the people who review it.
4. **Kai notes** (instances with a Keboola connection only). In `/admin/semantic-layer`, make sure a Keboola Metastore semantic source with a `connection_id` is enabled. Its sweep imports approved Kai notes (M5b). Without one, the source is absent, not failing.
5. **Tell the pilot users where to look:** `/memory/items` for what they receive, and **Suggest for everyone** in chat.

### Checks after enabling (record the results on #3837)

| When | Check | Where |
|---|---|---|
| +1 hour | Signals are arriving: counts by kind are rising. | `agnes admin memory signals list`, *Loop health* → Signals |
| +1 day | The re-extraction finished, and its cost is what the estimate said. | `/admin/session-analysis`, *Loop health* → Cost |
| +1 day | Proposals reach *Review*, memory checks run, and today's check spend stays under the budget. | *Review*, *Loop health* |
| +2 days | An approved item reaches a chat. Ask a question it answers, then look at the item's *Usage*. | *Memory items* → item → Usage |
| +7 days | Reviewer judgement per signal kind looks sane, with no kind mostly rejected. | *Loop health* → Reviewer judgement |
| +14 days on the pilot | **Criterion 7:** *Impact* shows proposals created, share approved, share verified, items delivered, and conversations attributed with their success rate against the same topics. Paste a screenshot and the `agnes admin memory impact --days 14 --json` output on #3837, and close TEAG-283. | *Impact* |

### Moving from development to pilot

Move on when the development instance has run at least 7 days with:
- no failed `corporate-memory-*` job left unexplained;
- check spend under budget every day;
- at least one item delivered and used.

Then apply the same settings to the pilot `<instance>`. Domains and curators there are the pilot owner's call.

### Turning it off

Set `corporate_memory_v2.enabled: false`. Nothing is delivered, and checks, re-checks and signal capture stop. Items, proposals and signals are kept. Session analysis returns to its version 1 prompt and re-extracts nothing (spec §5.1). There is no legacy store to fall back to (spec row 35).

---

## Out of scope (recorded for later)

- **Retargeting memory → semantic layer.** Needs entity resolution to an address and a data probe (semantic slice 2, #4013). Ruling 5.
- **Item-backed next-action chips.** Ruling 6. The #3837 follow-up box stays open with that ruling.
- **Analyst-corpus attribution.** Ruling 7. M3's hand-off stays open: a session processor that keeps tool results, and a bundle fetch that carries a conversation id.
- **Embedding grouping of open questions**, and notifications for new open questions. The page is the decision request for now (ruling 3).
- **Agent picking a group audience itself** (#3877 D2, second half). The review page now shows the hint; the agent still writes `audience: all`.
- **Charts on *Loop health* and *Impact*.** A dashboard pattern is #3131's PR, built after asking.
- **Migrating `/memory` and `/memory/d/{slug}` to React.** Ruling 2. #3178 and #3179 are not reused as pages. If `/memory/d/{slug}` is migrated later, #3179's `DetailPage` section skeleton, the stack subscribe mutation and the `memory_domain` gate seed can be lifted, using `EntityLookup.denied` instead of its `authorize` hook. #3178's page is retired, because `/corporate-memory` redirects. Its stack API wrapper is the only reusable piece.
- **M5c sources** (annotations, thumbs-down reasons, diff-based `CLAUDE.local.md`) follow this milestone (#3962). PR 2's *Open questions* is what makes their `knowledge_missing` output useful.
- **M4's check-job scheduler row is registered only when memory is on at scheduler start.** PR 4's re-check row avoids that. Aligning M4's row is a small follow-up, recorded in PR 4's description, not done here.

## Open questions for the spec owner (posted on #3837)

Each one says what the plan does until it is answered.

1. **The page name.** Spec §7 says `/admin/improvement`, "name to be settled against `GLOSSARY.md`". The plan uses `/admin/improvement`, nav label "Improvement", and adds **Improvement Loop** to the glossary. Confirm, or name it?
2. **Open questions as a term and an object.** The plan calls them **Open Knowledge Questions** (not "knowledge gap", which reads like a source gap). It groups them by normalised wording, and resolves them by an answer (written as a signal, so it goes to review) or a dismissal. A question reopens when new signals arrive after the decision. Spec §5.10 says "offered to a reviewer as a decision request". Is an answer-as-signal the intended decision request, or should answering write a proposal directly?
3. **What a failing re-check proposes.** §5.7 says "opens a `retire` or `update` proposal". The plan always opens an `update` that carries the unchanged statement and the failing run, and leaves retiring to the reviewer on the item page. Should it choose `retire` in some cases, for example when every supporting evidence row is withdrawn?
4. **Retargeting direction.** §7 lets a reviewer retarget between semantic and memory. The plan builds semantic → memory only, because memory → semantic needs an address and a data probe. Accept the one-way first cut?
5. **Where the user view lives.** §7 says "the existing `/memory` Library destination lists the items a user receives". `/memory` is a Jinja Library page, and the SPA rules keep a Jinja page in Jinja unless it is migrated. The plan adds a React `/memory/items` and links it from `/memory`. Acceptable, or should M6 migrate `/memory`?
6. **Dismissals in a shared session.** The plan drops an item in a co-session or agent session only when every person behind it has dismissed it, so one person's preference never narrows another's answers. Confirm?
7. **Impact's comparison.** Criterion 7 asks for success "against conversations in the same topics without one". With clustering off, the plan compares with all chat conversations and labels the basis. Only the chat corpus is attributed (M3). Is a chat-only, possibly topic-less comparison enough to call criterion 7 met on an instance without the `-rich` image?
8. **Staleness defaults.** The plan proposes retiring items with no use and no passing re-check for 90 days, and re-checks every 14 days. Spec §5.7 leaves "a configured window" open. Right numbers?
9. **Criterion 2's judge.** The harness matches proposals to lessons with a judge model, and a person reviews the matches before the numbers count. Is a hand-reviewed judge acceptable as "a reviewer would accept it", or must every proposal be scored by hand with the pilot rubric?
10. **Item-backed chips.** The plan does not rebuild them (ruling 6). Close the #3837 follow-up box as "not wanted", or keep it open for phase 2?

## Hand-offs this plan settles

- **#3877 R4:** open questions read `knowledge_missing` signals by kind (Task 8). Tick it when PR 2 merges.
- **#3877 R9:** the user docs cover the improvement agent's proposals (Task 15). Tick it when PR 3 merges.
- **#3877 D2, the review-page half:** the hint is shown on *Review* and the proposal page (Task 9).
- **#3962, `recheck_items` from withdrawal:** consumed by `request_item_rechecks` (Task 18). Tick it when PR 4 merges.
- **#3962, the M5 hand-off "a pipeline view naming unreadable Kai objects":** partly covered. *Loop health* shows Kai signal volume, but unreadable ids are not persisted by the sweep, so that item stays open on #3962.
- **#3837, item-backed chips:** ruled out of scope (ruling 6, open question 10).

## Self-review against the spec

| Spec requirement | Task |
|---|---|
| §5.6 minus items the caller dismissed | 12 |
| §5.7 attribution shown on the item page | 6, 10 |
| §5.7 re-checks open retire/update | 17, 18 |
| §5.7 staleness by evidence | 18 |
| §5.10 open questions | 8, 10 |
| §5.10 notification for source gaps | not in M6. It belongs to the semantic slice that opens source-gap proposals (#4013); the *Source gaps* tab lists them. |
| §7 admin page sections | 9, 10, 20 |
| §7 retarget | 7 (one way, ruling 5) |
| §7 user view, dismiss, flag → `user_corrected` | 12, 13, 14 |
| §7 REST | 6, 7, 8, 13, 19 |
| §7 CLI | 6, 7, 8, 13, 19 |
| §7 MCP: none | Global Constraints |
| §7 user docs | 15, 21 |
| §10.2 corpus | 1–4 |
| §10.6 cost per conversation | 4 |
| §10.7 Impact, live | 19, 20, runbook |
| §10.8 says lexical in pipeline view | 19 |
| §10.9 capture-negative corpus cases | 2 |
| §10.12 CBB slice on delivery change | 12 |
| §12.2–3 rollout | runbook |
