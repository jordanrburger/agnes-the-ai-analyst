# Data reach: webhook runs, channel answers, admin — implementation plan (2026-11-19)

**Spec:** `docs/superpowers/specs/2026-11-19-data-reach-owner-runs-channels-admin-design.md`. Read it
first; this plan adds file ownership, order and acceptance, and does not repeat the rules.

**Delivery:** one PR from branch `renatmagadiev/teag-1706-data-reach`. Three builders work in
parallel worktrees off that branch, one per part. The coordinator integrates, writes the changelog
fragment and the shared docs, verifies the integrated branch in a running app and opens the PR.

## Rules for every part

- Repository rules in the root `CLAUDE.md` apply: no comments in code, Postgres-only app state,
  every changed route keeps its authorization and audit posture, words from `GLOSSARY.md`, no
  customer names in shipped files, no new environment variable.
- No rollout switch and no kill switch: these are security fixes.
- Tests follow `CONTRIBUTING.md` → *Tests are the exception, not the default* and the
  `agnes-test-writing` skill. Name the exception for each new test in your report. API tests use
  `shared_app` / `seeded_app`.
- Verify by running: a focused API or runner-level call that shows the new refusal or the new
  narrowing, and the same call showing what still works. Put the commands and results in your report.
- Run `python3 scripts/verify_syncmap.py` and the tests you touched; do not run the broad suite.
- Reserved for the coordinator; do not edit: `changelog.d/`, `CHANGELOG.md`, root `CLAUDE.md`,
  `docs/sharepoint-document-access.md`, the spec and this plan. Report your changelog bullet and
  your note for `docs/sharepoint-document-access.md` (Known gaps) instead.
- Commit in your worktree with plain conventional commit messages that name TEAG-1706. No AI
  attribution of any kind (no `Co-Authored-By`, no generated-by footer).
- Stay inside your file ownership. If you must touch a file owned by another part, keep the change
  minimal, say so in your report, and say why.

## Part A — runs started by outside text (spec 5.1)

**Owns:** `app/chat/manager.py`, `app/chat/runner.py`, `app/chat/kai_engine_provider.py`,
`app/chat/tool_approvals.py`, `app/api/agent_memory.py`, `src/corporate_memory/agent_capture.py`,
`src/agent_tasks/**`, the server routes behind the posting tools (`/api/v1/agent-posts`,
`/api/v1/agent-tasks/*`, schedules, settings, standing instructions, channel replies, hand-off,
agent creation, secret offers), `app/artifacts/watch_delivery.py`, `src/artifacts/watches.py`, a
new module for the predicate (suggested `src/source_access/outside_text.py`), at most one Alembic
migration, `docs/agents.md`, user docs pages for triggers, schedules and artifact watches.

**Does not edit:** `src/source_access/session_origin.py` (part B changes its hint text; import its
constants only).

**Steps**

1. One predicate: is this run started by outside text? True for origin `webhook`, origin
   `artifact_watch`, and any later run of a task first opened by such a run. Decide how the mark
   travels with a task (`src/agent_tasks/commands.py` `dispatch_task` stores later runs as
   `schedule`). Prefer a field already on the task or run; a column is allowed if nothing fits.
2. Card answering: `_auto_allow_if_approved` and `_unattended_level_grant` in `app/chat/manager.py`
   allow nothing for such a run.
3. Posting tools: in such a run only `post_to_conversation`, `task_continue`, `task_wait`,
   `agent_task_list`, `ask_contact` and the read-only `*_get` / `*_list` tools work. Every other
   tool in `_POSTING_TOOLS` is refused on its server route, not only in the runner.
4. Memory: `write_memory` and `POST /sessions/{id}/memories` refuse with a code the run can report;
   `capturing_agent` skips these sessions.
5. Egress: `WebFetch`, `WebSearch`, every tool of an outside MCP server (read-only marks included)
   and the mandate wallet tools (`_MANDATE_AUTHORIZED_TOOLS`) are refused. Same on the kai engine,
   including `mcp__host__remember` and passthrough tools marked non-mutating.
6. Check whether the sandbox can reach the network or call write routes through the `agnes` CLI
   with the session token. Close the write routes; report the egress finding.
7. Record what a webhook- or Jira-started workflow step can do today (`src/workflows/agent_steps.py`,
   `app/api/workflow_triggers.py`). Do not change workflows.

**Acceptance:** a webhook run and an artifact watch run with a standing approval for a write tool
are refused that tool; a schedule run of the same agent still gets it. A task opened in a webhook
run and continued later stays restricted. `post_to_conversation` still works in a webhook run.

## Part B — channel answers (spec 5.2)

**Owns:** `app/auth/pat_resolver.py`, `app/auth/session_principal.py`, a new module for the
Everyone reach and the channel rule (suggested `src/source_access/channel_reach.py`),
`src/source_access/session_origin.py`, `services/slack_bot/**`, `services/teams_bot/**`,
`src/agent_scope_intersection.py` if the narrowing belongs there, Slack and Teams docs
(`docs/slack-*.md`, Teams docs) and the user docs pages for Slack and Teams.

**Avoid:** `app/auth/access.py`, `src/access_policy.py`, `src/sharepoint_access/scope.py` (part C).
If the narrowing cannot be done without them, keep the change to a call into your new module.

**Steps**

1. Everyone reach: for each resource type a channel session can read, the set the Everyone group
   reaches (Everyone grants, everyone-scope grants, packages). `list_for_groups(...,
   include_everyone=True)` in `src/repositories/resource_grants_pg.py` is the starting point.
2. Restricted items: a table with a row policy, and a collection read in `document` mode. A
   SharePoint collection in `collection` mode is not restricted by itself.
3. Narrow the session at token resolution for origins `slack_thread`, `slack_routed`,
   `teams_thread`: bound channel = agent ∩ mentioner ∩ Everyone reach minus restricted; unbound
   channel = mentioner ∩ Everyone reach minus restricted. Every reach check must see it, including
   row-policy and SharePoint reads, so no read can fall back to the mentioner's full access.
4. Any resource type you cannot narrow is refused in channel sessions; list them in your report.
5. Refusal hint for the model, so it says the data is limited and offers a direct message. Correct
   `_SLACK_ROUTED_HINT`. Rewrite `_notify_policied_scope` for the new rule; give Teams the same
   wording where it has a notice.
6. Direct messages and `/agnes` do not change.

**Acceptance:** in a channel session, a table granted to Everyone is readable; a table with a row
policy, a table granted only to the mentioner and a document-mode collection are not, with the
hint. The same reads in a Slack DM session still work.

## Part C — admin (spec 5.3)

**Owns:** `app/auth/access.py`, `app/auth/elevation.py`, `app/auth/super_admin.py`,
`src/access_policy.py`, `src/sharepoint_access/scope.py`, `src/rbac.py`, `app/resource_types.py`,
`app/switches.py`, `app/api/admin_sessions.py`, `app/api/admin_user_sessions.py`,
`app/chat/session_export.py`, `app/api/query_hybrid.py`, `app/api/query.py`, the policy preview
routes in `app/api/admin.py`, the access page and its records under `web/` if the right is shown
there, `GLOSSARY.md`, `docs/RBAC.md`, `docs/table-access-policies.md`, `docs/feature-flags.md`,
`docs/CONFIGURATION.md`, `app/user_docs/admin-access.md`, `app/user_docs/privacy-and-your-data.md`.

**Steps, in this order (C1 then C2):**

1. C1.1 With super admin mode off, an admin's collection search and file reads exclude collections
   owned by another person that nobody was granted. Management lists unchanged.
2. C1.2 Admin transcript, download, search, per-user download and the export behind them withhold
   chats with `private_since` set.
3. C1.3 A read let past a row policy or a document permission by `is_admin_bypass` writes the fact
   into that read's audit row, naming the tables or the collection.
4. C1.4 Remove the switch `admin_pause_covers_reads`; its behaviour becomes the only one. Follow
   the switch lifecycle in `docs/feature-flags.md` and close issue #5288 in the PR text.
5. C2 New right `full_data_access` (`CAPABILITY`, singleton), granted only explicitly; a super admin
   does not hold it implicitly. In super admin mode the row-policy and document bypass needs it;
   separate that decision from the grant bypass, which stays. Gate the policy preview routes,
   `POST /api/query/hybrid` and the direct `bq.` / `sf.` / `kbc.` admin paths of `/api/query` the
   same way. Granting is super-admin only and audited, like the other two rights. Glossary name via
   the `agnes-domain-language` skill.

**Acceptance:** with super admin mode on, a content admin without the right gets the row slice a
plain user gets and their own SharePoint reach; with the right they get everything, and the audit
row says so. With the mode off, an admin still bypasses and the audit row says so; a paused admin
does not bypass. An admin cannot find another person's private chat upload or a `private_since`
chat.

## Integration (coordinator)

Merge A, B, C into the task branch, resolve conflicts, write `changelog.d/teag-1706-data-reach.md`
and the Known gaps update in `docs/sharepoint-document-access.md`, run `verify_syncmap.py` and the
smoke lane, verify the three scenarios in a running local app (`verify-agnes-app`), run
`/agnes-review`, open the PR.
