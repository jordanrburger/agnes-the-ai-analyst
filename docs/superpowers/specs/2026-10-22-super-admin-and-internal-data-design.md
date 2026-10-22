# Super admin and internal data access — design

Status: owner decisions recorded 2026-10-22; awaiting approval of the document. File references are at `origin/main`
`64ca4a0712`.

## Why

Today one group, `Admin`, can do everything: run the instance, change every
setting, make other people admins, and read everyone's conversations,
transcripts and audit trail. On an organization's instance, the people who run
Agnes day to day are not necessarily the people who may read what colleagues
typed into it. The owner wants two things, and nothing more:

1. **An admin cannot make other people admins.** Only a new, smaller role — the
   **super admin** — decides who is an admin and who is a super admin.
2. **An admin does not read people's internal data.** Transcripts and the audit
   log of everyone become rights that only a super admin hands out. An admin
   keeps seeing Agnes usage (activity, tokens, cost, tools, adoption).

The boundary must be **hard**: an admin acting in bad faith must not be able to
get around it through any admin route, setting or secret, apart from the
accepted gaps listed below.

## Terms

| Term | Meaning |
|---|---|
| **Super admin** | Can do everything an admin can, plus: change who is an admin or super admin, grant and revoke the two internal-data rights, change server configuration and system secrets, and manage protected accounts. Holds both internal-data rights implicitly. |
| **Content admin** | Today's `Admin` group (stored name unchanged), minus everything this document moves to the super admin; shown as "Admin" while the switch is off (Decision 16). This document says "admin" for it. |
| **Transcript access** | Right to read other people's conversation content and what is derived from it. |
| **Audit log access** | Right to read the audit trail of everyone. |
| **Agnes usage** | Activity metadata: sessions, turns, tokens, cost, tool/skill/command counts, LLM calls without content, adoption, leaderboard, issue reports. Not conversation content and not the audit trail. |
| **Protected account** | A super admin, or anyone who holds transcript access or audit log access. |

New user-visible words go into `GLOSSARY.md` in the same change (rule 17). The
names above are proposals; the builder may refine wording with the glossary
skill but not the meaning.

## Goals

- Only a super admin adds or removes members of `Admin` and of the super admin
  set, through every surface (REST, CLI, MCP, React UI, directory sync).
- Only a super admin grants or revokes transcript access and audit log access,
  to a group or a person, admin or not.
- An admin without transcript access cannot read any other person's
  conversation content or anything derived from it; without audit log access
  cannot read anyone else's audit rows. Every person still reads their own.
- An admin cannot take over a protected account, cannot change sign-in
  configuration, server configuration or system secrets, and cannot run code
  on the server or redirect secrets to a host of their choice.
- Everything ships behind one rollout switch, default off. Off means exactly
  today's behaviour.

## Non-goals

- A general role system (content admin, server admin, …). Discussed and set
  aside; this is two concrete changes.
- Notifying people when their transcript is read.
- Changing what non-admins see.
- Changing how Agnes usage is computed or shown.

## Anti-goals (a failure even if it technically works)

- An admin can still reach transcripts or the audit log through a side door
  that is not listed under accepted gaps (broker replay, view-as, an internal
  table, an export, a derived summary, an agent run, a script).
- An admin can promote themselves: by adding themselves to a group, by naming a
  directory group as the source of `Admin` or super admins, by editing a
  setting, by resetting a super admin's password, or by minting a token from a
  secret they can read.
- Turning the switch on locks everyone out of the super admin role (no super
  admin configured).
- Turning the switch off is possible for an admin.

## Decisions made by the owner (2026-10-21/22)

1. Admin cannot name admins; only a super admin can.
2. Internal data = transcripts, derived summaries, view-as into conversations,
   and the audit log of everyone. Agnes usage stays with admins.
3. Today's admins lose internal-data access when the switch is on, until a
   super admin grants it.
4. Hard boundary (not just rules plus audit).
5. The first super admin is written into `instance.yaml` by whoever runs the
   instance; further super admins are added by super admins in the UI.
6. A super admin may grant internal-data rights to anyone, including people who
   are not admins (for example a compliance group).
7. Two separate rights: transcript access and audit log access.
8. Marketplace and initial-workspace hooks stay with admins; the resulting gap
   is documented, not closed.
9. The whole server configuration, including feature switches and sign-in
   settings, becomes super-admin only.
10. System secrets (LLM keys, SSO and OAuth clients, telemetry export
    endpoints and headers) become super-admin only. Data-source connection
    credentials stay with admins and stay write-only.
11. Delivered whole, not in phases: the super admin set, the two rights,
    server configuration, secrets and account management together, and it goes
    to any instance only when complete.
12. "The whole server configuration" means the `/admin/server-config` page and
    route, `agnes admin config apply`, the `POST /api/admin/configure` setup
    wizard and every overlay writer, with all their sections (including
    `data_source`, `extraction`, `marketplace`, `agents`, `retention`, `theme`,
    `instance`). Admins keep the separate management surfaces: data packages,
    catalog, source connections and their write-only secrets, marketplace
    repositories, agents.
13. No reset, set-password or invite link is ever returned to an admin. It goes
    to the person by email; on an instance without email configured only a
    super admin receives it.
14. Delivering marketplace plugins and the workspace prompt into server-side
    chat sandboxes stays with admins; the resulting gap is documented like
    Decision 8.
15. View-as requires transcript access.
16. With the switch on, the restricted role is called **Content admin**
    wherever a person sees it: the React UI and `/admin/access`, user docs,
    `docs/RBAC.md`, `GLOSSARY.md`, error messages and CLI help. Only the shown
    name changes:
    - The stored group keeps its name `Admin`. The code identifies it by that
      name (`SYSTEM_ADMIN_GROUP = "Admin"`, `src/db.py:3979`, about fifty
      references, and UI code comparing `name === "Admin"`), so existing
      grants, `is_user_admin`, token scopes and directory mappings
      (`AGNES_GROUP_ADMIN_EMAIL`, Okta/Entra `admin_group`) keep working.
      APIs keep returning `name: "Admin"` for scripts and add a display label
      the UI and CLI show.
    - URLs `/admin/*`, `agnes admin …` and `agnes init --as-admin` stay.
    - With the switch off the role is still shown as "Admin", because it still
      holds everything; off means no change from today. Docs describe both
      states.
    - The word goes through the glossary skill (rule 17): "Content admin" is
      the role, and "admin" for that restricted role goes on the avoid list.

The author's own calls marked *(author's call)* below were shown to the owner
with these questions and left unchanged.

## The model

### Super admin set

- A seeded system group (name per glossary, e.g. `Super Admin`), protected like
  `Admin` and `Everyone`: cannot be renamed or deleted.
- Membership comes from two places only:
  1. `access.super_admins` (list of emails), an `instance.yaml` key read live on
     every call (rule 5): removing an email revokes at once, and the UI cannot
     remove a listed person. It lives in the durable `instance.yaml` on the data
     disk (on the cloud fleet `/data/state/instance.yaml`, the file a VM
     replacement keeps; the static config folder on the boot disk is wiped by a
     replace), but **no API writes it**: `POST /api/admin/server-config`, the
     overlay writer and `agnes admin config apply` refuse the key for everyone,
     so it is the operator's lever, edited on disk. *(Builder's call made by the
     author: live, durable, API-locked.)*
  2. Members added by a super admin through REST/CLI/MCP/UI.
- A listed email confers nothing until the person signs in as themselves: only a
  super admin may create an account for a listed email, and an invite or reset
  link for it never goes to an admin (closes "create the listed account, take
  the link"). *(Author's call.)*
- Never from directory sync (Google, Entra, Okta, Keboola, SharePoint); the two
  rights may still go to synced groups. *(Author's call; it only narrows.)*
- Super admins are also admins for every existing `is_user_admin` check, so
  nothing an admin can do today is lost to a super admin.
- Break-glass: `agnes admin break-glass` (shell on the server, `source=
  'cli_break_glass'`) gets a super admin variant. Shell on the server is the
  operator, which is the same trust as editing `instance.yaml`.
- `/auth/bootstrap` on a fresh instance (no human admin yet) makes the first
  user an admin **and** a super admin, so a fresh instance with the switch on is
  never left without one.
- The scheduler principal (`scheduler@system.local`, authenticated by the
  `SCHEDULER_API_TOKEN` environment secret) keeps whatever authority the routes
  it calls need; it is operator-held, so it may be treated as super admin.
  Builder verifies which routes it calls.

### The two internal-data rights

- Granted by a super admin to a group or a person. Synced groups may receive
  them (a compliance group from the directory is the expected case), because
  the right lives on the grant, which only a super admin writes.
- Checked without the Admin pass-through: holding `Admin` does not imply them.
  `has_explicit_grant` (`app/auth/access.py:515`) skips the pass-through but its
  own docstring forbids using it as a security gate, so the builder adds a
  dedicated check (for example `can_read_transcripts(user)` /
  `can_read_audit_log(user)`) with tests, rather than reusing it as is.
  Representation (a `CAPABILITY` singleton resource, a dedicated table, …) is
  the builder's call; it must be Postgres-only (rule 4) and shown on
  `/admin/access` only to super admins.
- Super admins hold both implicitly.
- A holder who is not an admin gets **read-only** access to exactly the surfaces
  listed for that right (pages, REST, CLI `agnes admin sessions|activity …`
  read commands, MCP), and nothing else of the admin shell. Actions on those
  surfaces — annotate, reprocess, prune, download-all, session-analysis runs and
  taxonomy edits — need admin as well as the right. *(Author's call.)*

### What changes for an admin (switch on)

| Area | Admin without the rights | Needs |
|---|---|---|
| Agnes usage: `/admin/telemetry`, adoption, costs, leaderboard, `agnes admin telemetry …`, `agnes admin ask` (reads `usage_*` only), internal tables other than `agnes_audit` | unchanged | — |
| Issue reports | unchanged | — |
| `/admin/sessions` (list, kpis, search, transcript, download), per-user session list/download/download-all, corpus export, session-analysis routes and pages (facets, topics, summaries, extraction), `/admin/chat` tail and debug, agent run transcripts (`BASIS_ADMIN`), memory-review evidence links to transcripts, broker replay of any of these | refused (403 with a typed reason) and hidden in navigation | transcript access |
| View-as (entering it at all; and never into a protected account) | refused | transcript access |
| Reassigning unassigned telemetry sessions to an account (`PUT /api/admin/telemetry/identities/{id}`, `app/api/admin_telemetry_ingest.py:184`) — they carry prompt text, so assigning them to oneself would make them "own" | refused | transcript access *(author's call)* |
| Issues that session analysis files automatically (they carry conversation links and transcript-derived descriptions) | hidden | transcript access *(author's call)* |
| User feedback comments (`/api/admin/usage/feedback`), written by people for the operators like issue reports | unchanged | — *(author's call)* |
| `/admin/activity`, `/api/admin/activity*`, `/api/admin/users/{id}/activity`, `/api/admin/observability/*`, `/api/admin/session-analysis/audit`, `agnes admin activity`, MCP `activity`, other people's rows of `agnes_audit` | refused / hidden; own audit rows stay readable | audit log access |
| Per-object history built from audit rows: agent share/approval history (`app/services/admin_agents_inventory.py:808/841`), marketplace history (`src/marketplace.py:118`), store submission audit (`app/api/admin.py:18170`); usage aggregates computed from `audit_log` (`src/repositories/usage_pg.py`) | unchanged — they describe one object or an aggregate, not everyone's trail; server-config history moves with server configuration | — *(author's call)* |
| Membership of `Admin` and the super admin set (`/api/admin/groups/{id}/members`, `/api/admin/users/{uid}/memberships`, CLI `agnes admin group add-member/remove-member`, React `/admin/access`) | refused for those two groups; unchanged for other groups | super admin |
| Grants of the two rights; groups that carry them | refused | super admin |
| Server configuration: `POST /api/admin/server-config`, `POST /api/admin/configure`, every overlay writer (group sources, artifacts admin, kai e2b key, `persist_overlay_token` callers), `agnes admin config apply`, switches | refused; reading stays allowed with secrets masked | super admin |
| Sign-in: SSO config, `auth.*`, Okta/Entra group sources (including `admin_group`), identity relink and SSO/Okta/Entra binding deletes, `mcp.oauth_redirect_uri_allowlist` | refused | super admin |
| System secrets (see Decision 10 and the inventory) | refused | super admin |
| Data-source connection secrets, MCP shared secrets | unchanged, write-only | — |
| Protected accounts: reset/set password, delete, deactivate, activate, revoke tokens, revoke sessions, identity relink, view-as into them, ownership transfers away from them | refused | super admin |
| Code on the server: `POST /api/scripts/run` and `/deploy`, stdio MCP sources, `POST /api/admin/db/migrate` with a remote URL, MCP sources whose `auth_secret_env` names an environment variable outside an allowlist | refused | super admin |

Everything else an admin does today (users who are not protected, other
groups, grants other than the two rights, data packages, catalog, connectors,
marketplace, library, agents, data apps, issues) is unchanged.

### Rollout switch

- One `Switch` with `purpose="rollout"`, `default=False`, an `issue` and an
  `introduced` date (rule 19).
- The switch is **not editable through server-config** (`editable=False` with a
  `lock_reason`): the operator turns it on or off in the same durable
  `instance.yaml` as `access.super_admins`. While it is off nobody can add super
  admins or grant the two rights through any API, so an admin cannot pre-seed
  the role and then turn it on. *(Author's call — closes the bootstrap hole.)*
- The app refuses to apply it (logs an error, behaves as off, and the health
  report says so) unless at least one super admin resolves from
  `access.super_admins`, so nobody is locked out.
- Off: every new check collapses to today's `require_admin` behaviour.

### Threat model and accepted gaps

The boundary is against an admin acting in bad faith through Agnes itself. It
does not cover:

- **Marketplace and initial-workspace hooks, skills and MCP servers** that run
  on analysts' machines and can read their local transcripts (Decision 8).
- **Marketplace plugins and the workspace prompt delivered into server-side
  chat sandboxes** (`chat_bootstrap_marketplace`, `app/chat/workspace_prompt.py`),
  which can instruct in-Agnes agents to copy a conversation somewhere an admin
  reads it (Decision 14). Prompt text that lives in server configuration
  (`instance.custom_preamble` and the like) moves to the super admin with it.
- **Shell or infrastructure access** to the server, the database or the
  container: that is the operator, whose lever is `instance.yaml`.
- **The identity provider's own administrators**, who can assert any email in
  an allowed domain. Agnes cannot defend against its own SSO tenant.

The builder must close every other path found in the inventory below,
including those not obvious from a route name: `instance.custom_scripts` and
logo SVGs execute in a super admin's browser (they are server configuration and
therefore move with it), and secrets that can be redirected by editing an
endpoint next to them.

## Inventory (starting point, not exhaustive)

Gates today are `require_admin` unless noted.

**Becoming admin.** `app/api/access.py:1218` add member, `:1261` remove member,
`:2304`/`:2359` user memberships, `/grants:batch` `:2124`; CLI
`cli/commands/admin.py:1887/1900`; React `web/src/features/admin-access/api.ts:54`;
`SEED_ADMIN_EMAIL` seeding `app/main.py:2097–2160`; `/auth/bootstrap`
`app/auth/router.py:161`; break-glass `cli/commands/admin.py:2372`; scheduler
`app/auth/scheduler_token.py:75`; Google `AGNES_GROUP_ADMIN_EMAIL`
`app/auth/group_sync.py:404`; Okta `admin_group` `app/api/admin_group_sources.py:257/289`;
Entra `admin_group` `app/api/admin_group_sources_entra.py:173/189`, applied in
`app/auth/group_sources/apply.py:36/94` and `app/auth/microsoft_group_sync.py:300/375`.
Dead code: `app/api/users.py:276 _set_admin_membership`.

**Name promotion risk.** `ensure_system` (`src/repositories/user_groups.py:117`,
`user_groups_pg.py:116`, seeded from `app/main.py:1976`) promotes an existing
group of the same name to a system group. The super admin group must not be
claimable by pre-creating a group with its name.

**Account takeover.** `app/api/users.py:725` reset-password returns a URL,
`:757` set-password, `:696` delete, `:780`/`:796` deactivate/activate, `:818`
identity relink; `app/api/admin_sso.py:430`; Okta/Entra binding deletes
`admin_group_sources.py:411`, `_entra.py:317`; tokens `app/api/tokens.py:334/346`;
sessions `app/api/admin_user_sessions.py:488`; view-as `app/web/router.py:5602/5646`;
agent/artifact transfers `app/api/admin_agents.py:324`, MCP
`admin_agents_transfer` / `admin_artifacts_transfer`.

**Server configuration.** `app/api/admin.py:8904` server-config (editable sections
`:3179`, danger leaves `:3226`, writer `:8714`); `POST /api/admin/configure`
`:16591`; `app/api/db_state.py:476/482`; `app/secrets.py:66 persist_overlay_token`;
`cli/commands/admin_config.py:166`. Key registries that can carry a protection
mark: `_KNOWN_FIELDS` `admin.py:3606`, `server_config_layout.py:263`,
`app/switches.py:110`.

**System secrets.** `admin_ai_key.py`, `admin_chat.py:206/248`,
`admin_kai_e2b_key.py`, `admin_sso.py:281/298`, `admin_group_sources_entra.py:213/233`,
`admin_group_sources.py:313`, `admin_otlp_headers.py`, `artifacts_usage_telemetry_admin.py`,
`admin_product_events.py:348/368`, Slack/Jira/support/voice/push secrets,
`admin_wallet_secrets.py`, `artifacts_store_credentials_admin.py`, marketplace PATs.
Stay with admin: `admin_source_connections.py:2111/2168`, `admin_datasource_secrets.py`,
`admin_mcp.py:1763/1800`.

**Code and exfiltration.** `app/api/scripts.py:75/135` (state dir can hold the
JWT secret, `app/secrets.py:313/340`); stdio MCP `admin_mcp.py:1216`; MCP
`auth_secret_env` with no allowlist `admin_mcp.py:234` (compare
`admin.py:806 _validate_secret_env_names_in_patch`); `db_state.py:482`.

**Internal data.** Transcripts: `admin_sessions.py:611/785/2098/2549` and siblings,
`admin_user_sessions.py:157/266/344`, `admin_session_analysis.py` (all routes),
`conversations_export.py:115`, `admin_chat.py:328/374/408`,
`agent_runtime.py:2020` with `agent_run_access.py:56`,
`src/corporate_memory/evidence_links.py:58`. Audit:
`app/web/router.py:5284`, `app/api/activity.py:119/276/290`,
`app/api/observability.py:87/184/263`, `admin_user_sessions.py:429`,
`admin_session_analysis.py:709`, `cli/commands/admin_activity.py`, MCP `activity`
`foundation_tools.py:7956`, `agnes_audit` in `connectors/internal/access.py:170`
with the admin decision at `app/api/query.py:922` and `app/api/v2_sample.py:445`.

**Gate plumbing.** The broker recognises admin routes only by `require_admin`
among dependencies (`app/api/broker.py:173`); new gates must be recognised
there. `is_admin_session` (`app/auth/access.py:596`) must stay in lockstep with
`require_admin`. SPA routes marked `admin: true` resolve to `require_admin`
(`app/web/spa.py:1451`).

## Constraints

- Postgres-only for new state (rule 4); the DuckDB backend may keep today's
  behaviour with the switch refusing to turn on there, or implement it fully —
  builder states which.
- No new environment variables; `access.super_admins` is an `instance.yaml` key
  (rule 5).
- Every route keeps an explicit authorization policy and audit posture (rule 7);
  new grants and membership changes of the two groups are audited.
- REST × CLI × MCP parity for super admin management and the two rights
  (rule 8); user docs (`app/user_docs/admin-access.md`,
  `app/user_docs/privacy-and-your-data.md`), `docs/RBAC.md` and
  `GLOSSARY.md` change in the same PR.
- New React UI follows `web/src/patterns/` (rule 11): super admin management
  and the two rights live on `/admin/access`, visible only to super admins.
- No customer-specific content (rule 9).

## Left to the builder

- Representation of the super admin set and of the two rights, and the names of
  the new gate helpers.
- The exact typed error codes and messages.
- How navigation hides refused areas.
- Splitting the work into PRs, as long as the switch stays off until the whole
  boundary is in place.
- Which DuckDB behaviour to ship (see Constraints).
