# Org structure, steps 4–6: route, question handover, role addresses, changes, unit panel

TEAG-1705. Finishes the plan the product owner approved on 2026-11-11 (the "Organizační struktura v Agnes: návrh" artifact, steps 4–6) on top of W7 (#7548). Decided on 2026-11-16:

- **The route has no People-page UI.** A person asks their own Chief of Staff (or any agent); the agent knows the organisation through tools. REST and CLI give the same answer for parity.
- **The unit home is a unit panel** on the People page, like the person and agent panels, not a page of its own.
- **Everything ships under the `people` switch;** no new switch.
- **Everything else goes through any agent or chat** (16 Nov, later the same day): the route, role addresses and changes are tools in every chat and with every agent, not only the Chief of Staff; a handed-over question arrives as a card in the person's chat and in the inbox, and the person answers it there (an agent never answers for its person); an admin transfers a departed person's agents in chat with the existing admin tools.
- **The Operations and Coverage lenses are in** (16 Nov): two more views on the org chart, next to the unit panel.

From 2026-11-11 (unchanged): an unanswered agent question moves to the backup after a set time and then up the line, and everyone in the chain sees why they got it; workflows and approvals address a role instead of a name; Job Description suggestions come only from public traces (built); the unit home shows people and agents, Responsibilities, operations, coverage gaps and everything the unit owns.

Research behind this document: the agent question lifecycle (`src/agent_tasks/questions.py`, `agent_questions`), workflow bindings and approvals (`src/workflows/dsl.py`, `approvals.py`, `human_tasks.py`), directory history (`src/directory/derive.py`, `directory_imports`), unit data (`resolve.unit`, `unit_tree`, ownership tables). File references are in the PR descriptions.

## Goals

1. **Route.** `route(topic)` answers "who handles this": the agent that can do it now (one the caller may run), the person who answers for it and why (the Responsibility it matched), their backup with the handover delay, the escalation line, and where each fact comes from.
2. **Context.** An agent knows whom it works for: the caller's own card gains `colleagues` (people with the same manager); everything else (unit, manager, reports, Responsibilities, agents) is already on `directory_person("")`.
3. **Question handover.** An agent question to the agent's owner that stays unanswered for `people.handover_after_hours` (working hours, default 4, live) is handed to the agent's backup, then to the owner's manager, then up the line, until it is answered or expires. Each new addressee gets an inbox item (and the Slack/Telegram outbox) that says why ("You are Ondřej's backup; he did not answer for 4 hours"). Everyone in the chain may answer; the first answer wins and the rest are resolved. Who answered is recorded.
4. **Role addresses.** `resolve(address)` turns `lead:<unit path>`, `manager:<email>` or `responsible:<topic>` into the current person, with since when and why. A workflow binding of kind `role` carries an address and is resolved at run time wherever a person binding is used (approver, human task assignee, email recipient); the run log says whom it resolved to.
5. **Changes.** `changes(since)` lists who joined, left, moved unit, changed manager or title, and which agents lost their accountable person, from a new `directory_changes` log written where effective values change.
6. **Operations and Coverage lenses.** Two more views on the chart: `operations` marks people who got agent questions in the last 7 days, with the count on the card and a stronger tint for more; `coverage` marks the gaps (an agent without a backup or an active accountable person, a person whose Responsibilities have no backup, a topic only one person holds), with the reason on the card. Same `highlight` mechanics as W7 (`highlight_match`, `highlight_below`, reveal), for everyone, each card limited to what the caller may see.
7. **Unit panel.** `?unit_panel=<path>` opens a panel with: the unit's lead (derived), people and agents with counts, the unit's Responsibilities (from members' Job Descriptions), operations (questions to members in the last 7 days, median answer time), coverage gaps (agents without a backup or an active accountable person, Responsibilities whose holder has no backup, topics only one person holds) and what the unit owns (artifacts, data apps, Metric Owner metrics, decision and curated domains), each filtered to what the caller may see. Unit links in the panels open it; it offers "Filter by this unit".

## Non-goals

- A People-page "ask the organisation" box (decided 16 Nov).
- "Return to Ondřej" on a handed-over question, and handover of questions to contacts other than the owner: the owner is the accountable person the 11 Nov decision names. Later if asked for.
- Automatic transfer of a departed person's agents (stays an admin action, as decided 7 Nov).
- A stored unit lead; it is derived from managers.

## Design

### Route (`src/people/route.py`)
- Match the topic against Responsibilities with the People search ranking (`matched_responsibility`), people first, then agent Responsibilities. The best person match is `answers_for` with `why: "Responsibility: <line>"` and its source (`self`, the Job Description's `updated_at`).
- `can_do_now`: a ready agent the caller may run whose Responsibility matched, else a ready agent of `answers_for` the caller may run; none when nothing fits.
- `backup`: the backup of the agent in `can_do_now`, else the person's derived backup (`cards._backup`); `after` is the handover delay.
- `escalation`: `answers_for`'s manager line, up to three people, active accounts only, hidden people left out.
- No match: `answers_for: null` and the people whose title or unit matched, so the agent can say it does not know.
- Surfaces: `GET /api/directory/route?topic=`, `agnes directory route TOPIC`, MCP `directory_route` (read-only, people tool set, audited as a read).

### Question handover (`src/agent_tasks/handover.py`, migration)
- New table `agent_question_hops (question_id, seq, user_id, role[owner|backup|manager], reason, handed_at)`; the original addressee is hop 0. `agent_questions` gains `answered_by_user_id` and `handover_at`.
- `ask_contact` sets `handover_at = add_working_time(now, hours)` when the addressee is the owner and `people` is on.
- `sweep_questions` hands over due questions: next hop = backup (active, not yet in the chain), then the manager of the last person in the line (`manager_email` → active account); none left → wait for expiry. Each hop: insert the hop, update `addressee_user_id` to the new person, set the next `handover_at`, post the question card into the person's chat (their main conversation with the asking agent when they may run it, else their Chief of Staff conversation when `chief_of_staff` is on), add an inbox item `agent_question` with the reason, queue the outbox. Expiry is unchanged.
- Answering: allowed for any user in the hops; `answered_by_user_id` is set; other hops' inbox items are resolved; capability evidence credits `answered_by_user_id`.
- The question view gains `handed_to` (the chain with roles and times) and `why` for the viewer. The chat card and the inbox item show the why line.

### Role addresses (`src/people/roles.py`, workflows)
- `lead:<unit path>`: among people placed exactly in the unit, the one whose manager is outside it; several → the one with the most reports inside the unit; a tie → `role_ambiguous` naming the candidates. `manager:<email>`: that person's manager. `responsible:<topic>`: the route's `answers_for`.
- Answer: `{address, person, since, why}`; refusals `role_unknown`, `role_unresolved` (no active person), `role_ambiguous`.
- Surfaces: `GET /api/directory/resolve?address=`, `agnes directory resolve ADDRESS`, MCP `directory_resolve`.
- Workflows: binding kind `role` (`{"role": "lead:Finance/Controlling"}`) in the DSL schema and validator; `person_user_id` resolves a role binding at run time; readiness reports an address that does not resolve; the run event records `role → person`.

### Changes (`directory_changes`, migration)
- Table `directory_changes (id, email, kind[joined|left|moved|manager|title], before, after, source, at)`. `derive()` writes a row when an effective unit, manager or title changes and when a person appears; departures write `left`.
- `changes(since, limit)` adds agents whose owner was deactivated since then (`agent_place_pg.orphans`), for admins only.
- Surfaces: `GET /api/directory/changes?since=`, `agnes directory changes --since`, MCP `directory_changes`.

### Unit panel
- `GET /api/directory/unit-home?path=` returns the sections above in one call; every list is filtered to what the caller may see (private agents counted, not named, as on the person card).
- Web: `unit_panel` in `PeopleSearch`, exclusive with `person` and `agent`; `UnitPanel` in `web/src/features/people/`; `UnitLinks` in the panels open it; "Filter by this unit" sets the Unit filter.

## Constraints

- No new switch; every route answers `409 people_disabled` while `people` is off, and the handover runs only while it is on.
- Postgres only for the two migrations (A3); REST, CLI and MCP change together; `docs/api-reference.md`, `app/user_docs/people.md`, `GLOSSARY.md` (Route, Role address, Handover, Unit panel) and a changelog fragment per PR.
- No comments in code; basic tests for each new feature (rule 13).

## Delivery

Three PRs stacked on W7, each ready-to-merge with green CI and E2E on a dev image; only Zdeněk merges.

- **W8 (#?)**: route, context, question handover (migration 1).
- **W9 (#?)**: role addresses and workflow `role` bindings, directory changes (migration 2, chained after W8's).
- **W10 (#?)**: unit panel and the Operations and Coverage lenses.
