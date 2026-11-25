# A computer for every agent, and the rest of the first milestone: plan and checklist

> **For agentic workers:** this plan is the checklist of what the computers session owes the first milestone of `docs/superpowers/specs/2026-11-05-agent-computer-and-job-brief-design.md` (section 9) after C1 (`2026-11-05-computer-core.md`) and the live fixes (#6755, #6761). An item is done only when it is merged into `rnd` and verified on the R&D instance. Every PR targets `rnd` from a `claude/rnd-…` branch, behind the `computers` switch unless it says otherwise, and is merged by this session after the local gate (CI on PRs into `rnd` runs no pytest): `git merge origin/rnd`, one Alembic head, `make update-openapi-snapshot`, the smoke lane and the suites the diff touches.

**Goal:** every agent has its own computer by default, assigned through a Settings Change the owner can undo; owners share one computer between agents only by choice; the R&D host carries it; then the browser, logins, allowed sites and the hand request move into the computer (C2), boundaries and the action review land behind `agent_action_review` (C3), Teach a task reaches the Library (C5), and per-agent screens with the shared login store follow (C6).

**Status, 8 Nov 2026:** a tick below means merged into `rnd`, not done: by the rule above nothing is done before its R&D check. Every PR below is merged into `rnd`. C3's last two backend items (the Computer's Uses with the run's decisions, and open asks in `agent_attention`) followed in #6893; what remains of [`2026-11-07-agent-action-review.md`](2026-11-07-agent-action-review.md) is its R&D check. None of it is verified on the R&D instance yet: each merge message to the coordinator lists the check, and an item counts as done once that check passes there (C3's own R&D check is the last item of its plan).

**Decisions this plan rests on:** spec section 10, items 12 to 15 (7 Nov 2026, Zdeněk delegated to the coordinator).

## PR 1: a computer for every agent (`claude/rnd-computers-per-agent`, merged as #6812)

No migration: `computer_assignments` (agent → computer, one row per agent) already says which computer is an agent's; an agent's own machine is the computer its assignment points to that no other agent is assigned to. The machine's `name` is the agent's name and `is_default` stays false; "My computer" (`is_default`) remains the owner's own machine, used by conversations without an agent.

### Task 1: service, lazy creation and resolution

- [x] `src/computers/service.py`: `ensure_agent_computer(agent, owner_user_id) -> dict` creates the agent's machine on first need (`_new_row(owner, agent["name"] or "Agent", settings().kind, False)`, then `assign(agent_id, computer_id, owner)`), audits `computer.create` with `agent_id` and `for_agent=True`, and returns the existing assigned computer when one exists. When the host has no room, no machine is created and the owner's default computer is returned (a debug log names the reason): the owner already has `settings().max_per_owner` machines, or the sidecar's probe reports the pool's free space below `settings().pool_min_free_gb`.
- [x] Sidecar probe: `GET /probe` gains `pool_free_gb` (from Incus `GET /1.0/storage-pools/agnes/resources`, `space.total - space.used`, `None` when the pool is absent); `src/computers/config.py` gains `pool_min_free_gb` (default 5, `docs/CONFIGURATION.md` row).
- [x] `computer_for_run(agent, person_user_id)`: when the agent is owned by the person and has no assignment, call `ensure_agent_computer`; the shared-agent rule stays (a run by someone else never touches the owner's computer); without an agent the owner's default stays the answer.
- [x] `agent_computer(agent, person_user_id) -> tuple[dict | None, str]` returns the computer and its source: `own` (assigned and no other agent on it), `shared` (assigned, other agents too), `owner_default` (no assignment yet, this is what the first run would use until the machine is created), `none` (switch off or not the owner).
- [x] `src/computers/config.py`: `max_per_owner` default 3 → 10 (agent machines count against it); `docs/CONFIGURATION.md` row updated.
- [x] Tests in `tests/test_computers_service.py`: first run creates and assigns one machine named after the agent and a second run reuses it; at the owner's limit the agent falls back to the owner's default; a shared agent run by another person gets no owner machine; `agent_computer` sources.

### Task 2: REST, posture, docs rows

- [x] `app/api/agent_computer.py` on the agents router pattern (`app/api/agent_schedules.py`: owner-only, `_load_agent_by_slug`), behind `require_computers_enabled`: `GET /api/v1/agents/{slug}/computer` → `AgentComputerOut {computer: ComputerOut | null, source, view_path | null}`; `POST /api/v1/agents/{slug}/computer/start` (creates the agent machine when it has none, then `service.start`); `POST /api/v1/agents/{slug}/computer/hibernate`. Errors map like `app/api/computers.py::_mapped`. Register the router in `app/main.py` next to the computers router.
- [x] `src/audit_posture.py`: GET → `exempt:self`; start → `computer.start`; hibernate → `computer.hibernate` (the service already writes these actions; no new catalog action).
- [x] `docs/api-reference.md` rows; `tests/test_documentation_api_triple_surface.py` classification for the three routes (CLI `agnes agent computer …`, MCP `agent_computer*`); `tests/db_pg/test_endpoints_smoke.py` rows; `tests/test_route_auth_guard.py` passes without an exemption.
- [x] `make update-openapi-snapshot` (regenerates `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`; never merged by hand).

### Task 3: assigning a computer is a Settings Change

- [x] `app/api/agent_settings_changes.py`: field `computer` in `AgentSettingsPatch` (`str | None`: a computer id the owner owns, `"own"` for the agent's own machine, `""` to unassign), in `SETTING_FIELDS`, `LABELS["computer"] = "Computer"`; `current_settings` carries the current assignment's computer id (or `None`); `plan_patch` refuses a computer the owner does not own (`scope_item_not_accessible`); `apply_values` calls `service.assign` / `service.unassign` / `ensure_agent_computer`; undo restores the previous assignment through the same calls; `_change_rows` shows the computer's name. Not a critical change (applied at once in the owner's live turn, proposed otherwise, as today).
- [x] `PUT /api/v1/computers/{computer_id}/agents` stays for the Computers page; the agent panel and the CLI assign through the Settings Change so the owner gets Undo.
- [x] Tests: one applied change assigns, its undo restores the previous assignment; `"own"` creates the agent's machine once; an unowned computer id is refused.

### Task 4: CLI and MCP

- [x] CLI `agnes agent computer <agent>` (show: name, state, source, screen path), `agnes agent computer start <agent>`, `agnes agent computer hibernate <agent>`, `agnes agent computer assign <agent> --computer <id> | --own | --none` (through `POST /api/v1/agent-settings-changes`); `--json` on each; naming per `command-ux.md`. `agnes computer assign` stays.
- [x] MCP foundation tools `agent_computer` (read), `agent_computer_start`, `agent_computer_hibernate` in `app/api/mcp/foundation_tools.py` + `FOUNDATION_TOOL_NAMES`, hidden from chat sandboxes like the topics tools; `tests/test_mcp_tool_parity.py` passes.
- [x] CLI tests in the owning CLI test file; MCP visibility test extended, not a new file.

### Task 5: docs and words

- [x] `docs/computers.md`: a section "A computer for every agent" (lazy creation, sharing by assignment, the Settings Change, the fallback to the owner's machine when the host has no room, what R&D sets: `max_running: 6`, `terminate_idle_days: 30` with notice to owners, a small `disk_gb`); the capacity section names the per-agent numbers for an `e2-standard-8` and an operator step "Move the pool to a dedicated disk" (100 GiB or more, the 24 GiB loop file holds roughly six to ten machines) that a session never performs.
- [x] `app/user_docs/computers.md`: "Your agents' computers" (each agent gets its own on first use, named after it; share by assigning; Undo).
- [x] `GLOSSARY.md` **Computer**: per agent by default; **Settings Change** gains the computer field in its list.
- [x] `docs/feature-flags.md` `computers` row: mention the agent's computer routes and tools.
- [x] No changelog fragment: the feature has not shipped and `changelog.d/computers.md` describes it; amend that fragment's bullet only if it contradicts the new default (it says "assign agents to a computer", still true).
- [x] `docs/c4/`: no new element; the `computer` description gains "one per agent by default"; regenerate.

### Task 6: gate and merge

- [x] `python3 scripts/verify_syncmap.py --base origin/rnd`: 0 blocking on changed paths. Smoke lane green. `tests/test_computers_*`, `tests/test_chat_*computer*`, `tests/test_agent_settings_changes*`, `tests/test_mcp_tool_parity.py`, `tests/test_documentation_api_triple_surface.py`, `tests/test_route_auth_guard.py`, `tests/test_audit_*posture*.py` green.
- [x] `git merge origin/rnd`, snapshot regenerated, ready, merge; message to the coordinator: PR, commit, "no migration", what to verify on R&D: an agent's first chat creates "<agent name>" on `/computers` and runs `docker run hello-world` there; a second agent of the same owner gets its own; `agnes agent computer <agent>` shows it; assigning through the agent's settings is undoable.

## Later PRs of the milestone (one plan file each, written when the previous PR has merged)

- [x] **C2a Browser in the computer** (`claude/rnd-computers-browser`): Playwright MCP from the desk image wired into the runner inside the computer with `DISPLAY=:99` and `PLAYWRIGHT_BROWSERS_PATH`; the agent is told it has a browser and a desktop; the chat sandbox's egress allowlist and path guard are lifted inside the owner's computer (the computer's own `allowed_origins` govern instead). Inputs: TEAG-1458 "Inputs for C2 and C3". Merged: #6848.
- [x] **C2b Allowed sites and saved logins** (`claude/rnd-computers-logins`): `allowed_origins` per computer enforced by the Playwright MCP and the vault extension; saved logins in the vault filled by the extension; the one-time setup; Take control / Hand back on the screen. Merged: #6861.
- [x] **C2c Hand request** (`claude/rnd-computers-hand-request`): a run parks on a hand request that reaches the owner (web now, phone later) and resumes. Merged: #6850.
- [x] **C3 Boundaries, probation, action review, ledger** (`claude/rnd-agent-action-review`, switch `agent_action_review`): boundary data model (the Bot otce session reads it at creation), probation (default on, chosen at hire), the judge generalised from #5739 (merge its branch, never a copy), review answers allow / ask / refuse, Always allow and Never, the decision ledger; cards in Needs you are built by the prototype session from this API. Merged: #6822, #6838, #6854, #6866, #6872, #6893.
- [x] **C5 Teach a task** (`claude/rnd-teach-a-task`): a taught task saved into the Library with its steps. Merged: #6878.
- [x] **C6 Per-agent screens and the shared login store** (`claude/rnd-computers-screens`): one Xvfb display and Chromium profile per agent session, logins injected from the computer's login store; rehearsal on Shadow Runs. Merged: #6886; rehearsal #6875, #6884, #6889.
- [x] **Builder APIs** (served from the PRs above): the agent's computer (PR 1) and boundaries (C3) as API and MCP; the Bot otce session and the prototype build the forms. Merged: #6812, #6822.

## Not in this plan

Phase 2 (the agent's own identity, action hooks, the multiplayer computer, the owner's local computer) and phase 3 (payments) stay as decided on 5 Nov. The fleet module does not install Incus yet (#6761 documents the host steps). Growing the R&D pool is a host operation this session cannot perform: it is named in each PR message to the coordinator until done.
