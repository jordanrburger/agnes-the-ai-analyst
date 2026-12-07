---
paths: ["src/corporate_memory/**", "src/session_analysis/**", "src/session_telemetry/**", "src/session_sensitivity/**", "src/company_decisions/**", "src/semantic/**", "src/*memory*.py", "src/knowledge_*.py", "src/conversation_export.py", "src/claude_md.py", "src/repositories/*memory*.py", "src/repositories/*session*.py", "src/repositories/improvement_proposals_pg.py", "src/repositories/company_decision*.py", "services/session_processors/**", "services/*_bot/**", "services/scheduler/**", "app/api/*memory*.py", "app/api/knowledge_*.py", "app/api/otlp.py", "app/api/admin_telemetry_ingest.py", "app/api/upload.py", "app/api/company_decisions.py", "app/api/admin_session_*.py", "app/auth/session_sensitivity.py", "app/chat/*memory*.py", "app/chat/session_context.py", "app/chat/manager.py", "app/worker/kinds_*memory*.py", "app/worker/kinds_*session*.py", "config/claude_md_template.txt", "cli/lib/pull.py", "cli/lib/personal_rules.py", "scripts/eval/**", "docs/eval/**", "app/user_docs/brain.md"]
---

# The Brain

Your change touches the Brain or something it depends on. Part 1 says what the
Brain is for and how we work on it, in plain words. Part 2 maps each part to
the code and says how your change affects it and how to check it. When this
file is wrong, change it in your PR.

## Part 1: how we work on the Brain

### What it is for

Agnes should answer better the more people use it. When a person teaches or
corrects Agnes, later sessions use that knowledge: that person's own sessions
(personal memory) and the sessions of everyone who may see it (company memory,
definitions, company decisions). Both count. Judge every change by these
goals, and say in the PR when a change makes one of them worse:

1. **Fast.** A correction is usable in a new session within about three
   minutes. This is the target; today the full loop takes hours.
2. **Reaches the right people.** The person who made the correction, and the
   others who may see where it came from. No one else.
3. **Right, and stays right.** The next answer is correct, later answers stay
   correct, and nothing else gets worse.
4. **Hears every surface.** Corrections in web chat, Slack, the CLI, Claude
   Code, Codex and Cowork all reach the Brain.
5. **Worth its cost.** The spend per correction that ends in a right answer
   goes down.

Direction, not built yet: the company context a session gets fits the person.

### How the loop works

1. **Listen.** Conversations arrive from every surface.
2. **Analyse.** The Brain finds moments where a person taught or corrected
   Agnes, with the person's own words as evidence.
3. **Capture.** Each moment becomes company knowledge, a personal note, an
   agent lesson or a question, or is dropped. A personal note is stored
   straight from the session, without checks or approval, and that is
   intended: people may keep anything there. Steps 4 to 6 are for company
   knowledge.
4. **Propose.** An agent drafts the change to what the Brain knows.
5. **Check.** The draft is tested: a question is asked with and without it.
6. **Approve.** A rule or a person approves the draft.
7. **Store.** The knowledge is kept for the company, a group or one person.
8. **Deliver.** New sessions get the knowledge at start or find it by search.

### Where knowledge belongs

What a term means or how a figure is computed belongs in the semantic layer.
Context, team rules, exceptions and where data lives belong in memory. When
they disagree, agents follow decisions, then definitions, then learned items,
then documents.

### How we work

- **Measure before you claim.** Count corrections (by people, by agents, in
  conflict), reach (the same person and other people), time, failures and
  cost. Show a baseline and the current value, not one number.
- **Name the target first.** Before the change, say which goal moves, by how
  much, and what must not get worse.
- **Prove it the way a person uses it.** For a change on the correction path:
  one person corrects Agnes, and a second person who is not an admin gets the
  right answer in a new session. Admins see everything, so they hide access
  gaps.
- **Test one step alone, then the whole loop.** Change one thing (a model, a
  prompt, a setting) and judge that step without replaying the others.
- **Compare fairly.** Use the same judge for both sides.
- **Spend with sense.** Rerun scoring when the change needs it, without asking.
  Ask the Brain owner only before a paid run estimated at more than $100.
- **Switches.** A change may ship without a switch.
- **The Brain stays reachable.** The main menu's Brain entry always opens the
  Brain with its side menu, and every Brain part, the knowledge graph Map
  included, stays reachable from that side menu. A change that moves one keeps
  a path to it. `web/src/chrome/AppRail.test.tsx` and
  `web/src/routes/knowledge/knowledge.test.tsx` hold this.
- **One list of Brain pages.** A new Brain page is added to the page registry,
  `web/src/features/knowledge/brainPages.ts`, in the same PR: its part, its
  menu group, who sees it and the routes it owns. With `brain_home` on, the
  Brain menu, the parts map on Brain home and the map on Admin › Brain are
  built from that list, so a page left out of it is missing from all three.
  A page kept off the menu and map says why in `hidden`.
  `web/src/features/knowledge/brainPages.test.ts` fails when a Brain route has
  no page in the list or a shown page has no part.
- **One word per thing.** A Brain screen calls each thing by its `GLOSSARY.md`
  term, the same on every screen and in the docs: Domain, Company memory,
  Semantic layer, Certified query, Domain Owner. To rename something, change
  the glossary first, in the same PR.
- **Keep open questions configurable.** Who approves company knowledge (some
  organizations require a person), how a conflict between two people is
  settled, per-person context, and what the knowledge graph holds. Build these
  behind an instance setting or a switch, not as fixed behaviour.

## Part 2: for agents

Detail: [`docs/corporate-memory-v2.md`](../../docs/corporate-memory-v2.md),
[`docs/session-analysis.md`](../../docs/session-analysis.md) and its rule
[`session-facet-analysis.md`](session-facet-analysis.md),
[`docs/semantic-layer.md`](../../docs/semantic-layer.md),
[`GLOSSARY.md`](../../GLOSSARY.md) → *Brain*, *Memory*, *Session Telemetry*.

### A. The loop in the code

1. **Listen.** Chat corpus `chat_sessions` (web chat, Slack, Telegram, agent
   API); analyst uploads `agnes push` → `app/api/upload.py`; client telemetry
   over OTLP from Claude Code, Codex and Cowork, `app/api/otlp.py` →
   `src/session_telemetry/` → `client_sessions`. MCP tool calls carry no
   prompts or answers, so session analysis has nothing to read from MCP
   clients.
2. **Analyse.** `src/session_analysis/extract.py`,
   `services/session_processors/`. Chat waits the larger of
   `session_analysis.quiet_minutes` (default 5) and `SETTLE_WINDOW`, then the
   next sweep (`session_analysis.interval`, default 60 minutes). Telemetry
   waits 30 quiet minutes (`QUIET_PERIOD` in `facets_store.py`). Signal kinds:
   `src/session_analysis/signals.py`.
   The fast path (`brain_fast_path`, `src/corporate_memory/fast_path.py`,
   `app/worker/kinds_brain_fast_path.py`) scores each new message with a
   classifier and analyses a flagged conversation at once, then proposes and
   checks its signals at once. A change to message text, embeddings or the
   built-in model changes its scores: retrain each model's head with
   `scripts/train_fast_path_head.py`. A new built-in model needs its own head
   (`tests/corporate_memory/test_fast_path.py` fails without one). With
   `brain_fast_path_scorer: decision_model` a self-hosted decision model
   (`src/decision_model.py`, Kev's `/v1/systemone` API) scores instead, with
   the questions and cutoffs of `fast_path_heads/<decision_model.model>.json`;
   its state must match the training layout (`decision_state`). Session
   sensitivity can use the same client (`session_sensitivity_scorer`).
3. **Capture.** `src/corporate_memory/capture.py`, `personal_signal_pass.py`.
   Explicit capture skips the sweep: `explicit_capture.py`, MCP `remember`.
   Personal notes are written by `personal_capture.py` with a duplicate check
   only: no proposal, check or approval. Do not add fact checking there.
   Comments on Brain pages are a capture path too: `src/brain_pages/comments.py`
   records an `item_report` for a comment on a statement, a page signal for one
   elsewhere on a topic page; they never get owner or auto trust. Outcomes are
   posted back to the thread by `settle.py` (job `brain-pages-settle`).
4. **Propose.** `improvement_agent.py`, hourly.
5. **Check.** `check_runner.py` every 10 minutes; `recheck_runner.py` hourly.
6. **Approve.** `policy_decision` in `policy.py`, `review.py`. The instance's
   `approval_policy` decides; the default `review` waits for a person.
   With `brain_autopilot` (`src/corporate_memory/autopilot.py`) steps 4 to 6
   change: a conversation is proposed right after capture, without memory
   domains; no checks run; `ai_judge.py` approves or rejects each proposal
   with one model call as `agnes-autopilot`. Conflicts, defined terms and
   widening an item stay with people (`held_for_people`); with
   `corporate_memory_v2.autopilot_reach: everyone` (`reach.py`) knowledge is
   proposed for everyone and a widening from a group is judged too, except in
   a `sensitive_domains` domain, from a private conversation or holding a
   secret; `POST /api/memory/autopilot/widenings` widens stored items once.
   The exception to people is also a conflict
   settled by agreement: more people behind one version than behind the
   stored item (`agreement.py`). An open question a stored fact answers is
   closed by Agnes (`answered_questions.py`).
   Under autopilot the improvement run also sorts each `source_gap` and
   `knowledge_missing` remark into one of five places (definition, brief,
   data request, question, drop); a brief is one living source gap per
   subject, and the open backlog is regrouped once the same way. A brief
   older than `SORT_VERSION` (`remark_sort.py`) is sorted again remark by
   remark and split, so a change to the sort prompt that changes subjects
   bumps it. Open
   definitions are shown only on Brain Pages, under "Not settled yet"
   (`src/brain_pages/unsettled.py`, org-wide only). Conversation analysis
   records access problems as source gaps on every instance.
7. **Store.** Memory Items with a scope (`src/corporate_memory/scope.py`),
   Memory Notes, agent notes, definitions (`src/semantic/`), decisions
   (`src/company_decisions/`). A memory item that names a defined term waits
   for a person. Precedence text:
   [`app/user_docs/brain.md`](../../app/user_docs/brain.md).
8. **Deliver.** `delivery.py`, `app/chat/session_memory.py`,
   `src/memory_rules.py`, `cli/lib/pull.py`, `config/claude_md_template.txt`.
   Search: `knowledge_search`, `glossary_search`, `get_semantic_context`,
   `decisions_list`. External MCP clients get no pushed memory, only the
   tools.
   With `brain_pages`, `src/brain_pages/` also publishes the items as pages
   (`sync.py`, job `brain-pages-sync`, per audience, so a page never shows more
   than a session would receive); `knowledge_search` hits carry `page_url`.
   Brain Artifacts (Final artifacts an owner added, `src/artifacts/brain.py`)
   are found by search (`artifact_list` with `in_brain`) and listed on Brain
   pages (`src/brain_pages/brain_artifacts.py`), never pushed; `delivery.py`
   is unchanged. The Brain identity cannot read what is shared with Everyone
   or a domain's groups, so a member `covers()` proves readable by the whole
   audience is admitted to that Brain's Space by `brain_admission`
   (`src/artifacts/spaces.py`) alone: Brain identity, `brain` origin Space of
   that audience, `covers()` re-checked at write time.

**Hidden test data.** A Brain Score run that tests the loop on a real instance
writes real rows tagged with its run id in `test_run_id`
(`src/brain_testing/`). Every table in `TAGGED_TABLES` carries the tag; Core
inserts stamp it from the bound run, a raw `INSERT` writes `stamp_value()`.
Every read of a table in `GATED_TABLES` skips tagged rows unless their run is
bound: `MemoryReader` clauses do it, any other query adds `visible(table)` or,
in raw SQL, `visible_sql(alias)` run with `with_run(params)`. A new tagged table
goes into `TAGGED_TABLES` with an Alembic revision. Checks:
`tests/brain_testing/test_hidden_test_data.py` (schema, raw SQL) and the
autouse guard in `tests/conftest.py`, which fails any test whose SQL reads a
gated table without the gate. Chat tables are tagged but owner-scoped: only the
Brain's own walks over chats (`list_completed_between`, the conversation
export) skip test chats. The ops export views and `session_conversation_paths`
skip tagged rows. Maintenance paths that must see every row (migrations,
account merge, cleanup) run under `every_test_run()`. While a run is bound,
nothing leaves it: `publish_notification`, push `enqueue` and job `enqueue`
(both backends) record the effect in `brain_test_held` and do nothing else
(`src/brain_testing/holdback.py`), so no person hears of a test and the
runner, not the queue, calls each next step. A new channel that reaches a
person starts with the same `holding()` check. The database backs this up: while
a run is bound every transaction carries `agnes.test_run`
(`src/brain_testing/guard.py`), and trigger `brain_test_guard` on each tagged
table tags an untagged insert and refuses to update or delete a row the run
did not write (migration `0731`). Copy-on-write: inside a run, `review.decide`
first points a proposal's target and conflict items at the run's shadows
(`memory_items_repo().shadows_for_run`: a tagged copy with `shadow_of` = the
real id, its current revision and domains), so the decision changes the copy.
`visible(table)` and `visible_sql(alias, "memory_items")` return the run's
shadow in place of the real item; a read of a table in `SHADOWED_TABLES` that
can return real rows must use them (both guards check it). Each loop step's decision is an
`agnes.brain.step` span (`@brain_step(step, describe)`,
`src/observability/brain_step.py`); a new step gets the decorator and a
describer that reads its own return value. A story's
model calls go through the providers' `extract_json`, which `@taped`
(`connectors/llm/tape.py`) hands to a bound tape: `src/brain_score/recording.py`
records them, or replays them keyed by purpose and a request digest with ids
and timestamps masked, remapping the run's own ids into the answer. A replay
builds each story chat's conversation record at the clock the recording kept
(`clocks`), so dates a prompt states match and recorded answers stay right;
never mask or shift a date instead. A Brain step that
calls a model another way is not recorded, so route it through `extract_json`.

**Copies from another instance.** An Instance mirror target holds rows copied
from a source instance (`src/instance_mirror/`,
[`docs/instance-mirror.md`](../../docs/instance-mirror.md)); each copied root
carries `mirrored_from`. A worker that calls a model or reaches a person never
picks a copy: its candidate query adds `own_sql`/`own_clause` (or
`own_thread_sql`/`own_thread_clause` for a `(source, thread_id)` table) from
`src/instance_mirror/gate.py`. A new worker of that kind starts with the same
gate.

Switches: `session_analysis` and `corporate_memory_v2` start on, as kill
switches; `personal_memory_capture` starts off. An instance with either kill
switch off has no loop.
Full list: `app/switches.py`. Name the
switches your change needs in the PR.

### B. What your change does to the Brain

Each entry says what the area does to the Brain and one way to check it. The
checks are examples, not a required procedure: use what fits your change,
skip what does not apply, and say in the PR what you checked.

- **OTLP ingest, session telemetry, client identities** (`app/api/otlp.py`,
  `src/session_telemetry/`, `app/api/admin_telemetry_ingest.py`). Decides
  which Claude Code, Codex and Cowork sessions the Brain hears, whose they are,
  and how soon. The client identity comes from `user.account_uuid`,
  `user.account_id`, `user.email` or `user.id`. The owner is the token's
  person, or for a service account the management email, then the client
  email, then an admin's assignment (`src/session_telemetry/ownership.py`).
  Client setup: [`docs/session-telemetry-managed-machines.md`](../../docs/session-telemetry-managed-machines.md).
  A session whose owner comes only from the client's email
  (`owner_source == "client"`) is analysed but feeds no memory
  (`facets_store.feeds_memory`). Without prompt and answer text there is
  nothing to learn from. A session marked private keeps its text out of
  capture. *One way to check:* send a real session from a client; run
  `agnes admin telemetry ingest-status`,
  `agnes admin sessions list --source telemetry`,
  `agnes admin session-analysis status`; its facets
  (`GET /api/admin/session-analysis/facets`) show the knowledge signals; a
  private session stores none.
- **Chat runtime, transcripts, the Slack, Telegram or Teams bots,
  `src/conversation_export.py`.** Changes the chat corpus. A signal needs the
  person's own words; text from the assistant or another agent is not a
  correction. *One way to check:* run facet analysis on a session with a correction typed
  by a person; the signal and its quote are there.
- **What a session gets at start:** rule files, the CLAUDE.md template,
  `agnes pull`, MCP instructions and tools; for web chat
  `app/chat/session_context.py` and `app/chat/manager.py`. Company items are ranked by support, recent use and
  freshness, not by the question, and cut to a size budget (`delivery.py`).
  Personal notes go only into a private conversation of that person
  (`app/chat/session_memory.py`). The same step writes semantic and
  data-overview files. *One way to check:* a second person who is not an admin receives
  the item in a new session and uses it.
- **Groups, grants, RBAC, session sensitivity, private or restricted
  sessions.** Changes who receives what (`delivery.py` `audience_for`).
  *One way to check:* test as a person who is not an admin; an item never reaches a person
  who cannot read its source.
- **The semantic layer.** Changes definitions and the defined-term guard,
  which reads models and metrics (`source_gaps.py`). *One way to check:* a memory item
  that names a changed term still waits for a person.
- **Models, routing, prompts or workload tags of model calls.** Every Brain
  model call carries its workload tag
  ([`llm-cost-accounting.md`](llm-cost-accounting.md)), or its cost disappears
  from the Brain's numbers. *One way to check:* `agnes admin telemetry llm-cost --by
  purpose` shows the call under its purpose.
- **Scheduler intervals and per-run caps** (`max_conversations_per_run`,
  `SESSION_PROCESSOR_MAX_PER_RUN`). Changes how fast a correction moves and how
  many sessions are analysed. *One way to check:* time each step of one correction.

### C. Where the numbers come from

- Corrections: signal kinds in `src/session_analysis/signals.py`.
- Reach: delivery and use in `src/corporate_memory/usage.py`;
  `/api/memory/impact` counts the conversations an item reached. The split
  into the same person and other people is not computed yet.
- Time per step: each step stores a timestamp; nothing computes the total yet.
  For the fast path, the `fast_path` section of `/api/memory/pipeline` gives
  minutes to analysis and proposal, the catch rate and the comparison with
  the later full analysis.
- Loop health: `/api/memory/pipeline` (`loop_health.py`); failed analyses:
  `agnes admin session-analysis status`.
- Cost: `agnes admin telemetry llm-cost --by purpose`.
- Speed of the Brain pages and their API calls:
  `python -m scripts.eval.brain_page_speed`, how to read it and find causes
  in [`brain-page-speed.md`](../../docs/eval/brain-page-speed.md).
- Prometheus has no Brain metrics yet.

### D. How to run the checks

- In the running app: [`verify-agnes-app`](../skills/verify-agnes-app/SKILL.md).
- On a client's own instance and questions: `python -m scripts.eval.client_set ask`
  ([runbook](../../docs/eval/client-question-sets.md)) asks a question set with known answers
  and compares the scorecard with the previous run.
- On the synthetic company: `python -m scripts.eval.run_eval check`, baseline arm
  against candidate arm
  ([runbook](../../docs/eval/company-brain-evaluator-runbook.md)), against an
  instance whose chat runs on the docker provider. A run prints its
  cost estimate before its first call; set `--max-usd` to it. Above $100
  estimated, ask the Brain owner first.
- A switch is on or off for a whole instance, so it is not a holdout.
- In the PR: before and after numbers, how many sessions, which judge, what it
  cost.
