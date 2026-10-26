# Scout in Agnes: the engine and knowledge behind each person's Chief of Staff

20 Oct 2026 · Jordan Burger · Status: draft for review, not built.

**Part 1 is for people** (five minutes): what changes for a person who uses Scout, what stays private, and what it costs. **Part 2 is for coding agents**: rulings, terms, each piece with what exists, the design, and a build order of slices with "done when".

Builds on the [Chief of Staff design](https://github.com/keboola/agnes-the-ai-analyst/blob/hack/workforce/docs/superpowers/specs/2026-10-20-chief-of-staff-design.md) (Matyáš Jirát, branch `hack/workforce`, pieces CS1–CS7), the [unified memory scopes design](2026-10-12-unified-memory-scopes-design.md), the [agent schedules design](2026-08-17-agent-schedules-design.md), [`docs/cloud-chat.md`](../../cloud-chat.md) and [`docs/source-permissions.md`](../../source-permissions.md) → *Private sessions*.

---

# Part 1 — For people

## The idea

Scout is a personal chief of staff. Today it runs on a person's own laptop: a Claude Code plugin plus an engine (`scoutctl`) that runs briefing, consolidation, dreaming and research sessions on a schedule. Each session reads the person's Slack, mail, calendar, Linear and GitHub and writes what it learns into a git repository of Markdown notes. Scout calls that repository the **vault**; the person reads it in Obsidian.

This design builds Scout into Agnes. Every person in Agnes gets one Chief of Staff (the CoS design). For a person who uses Scout, Scout *is* the engine and the knowledge behind that Chief of Staff. There is one personal agent per person, never two.

Three things change for that person:

1. **Their notes live in Agnes too.** Agnes hosts a private copy of their Scout vault, called their **Personal Knowledge Repository**. Their laptop keeps the full vault and syncs with it. That includes personal notes, which are marked private and stay the person's alone. Only machine files and trading never leave the laptop.
2. **Their Agnes conversations can use their notes.** In a conversation that is theirs alone, with their own agent, the agent can search and read their repository: "what did we agree with the vendor last week?" Nobody else's agent can, and neither can an admin.
3. **Scout can run in Agnes when the laptop is closed.** The morning briefing can run in Agnes at 08:00 instead of on the laptop. It uses the person's Agnes connections and the Agnes budget, not their personal Claude login. Only one place writes the repository at a time.

## What stays private

**The repository is the person's alone.** Only the person reads it. Their own agents read it only in conversations no one else can open. Agnes admins cannot read it: they see its size and when it last changed, and can erase it when a person leaves. The people who run the server machine can read its disk, as with any data on that machine. That now includes personal notes (family, health, home), because the whole vault syncs except machine files and trading (Jordan's ruling, 20 Oct).

**Another person's agent learns nothing from the repository yet.** The Chief of Staff design says "open first": one CoS tells another anything, and rules come later. **For Scout content, this design says the opposite.** Nothing from the repository, and nothing learned from it, reaches another person's agent until two things exist:

- a per-note privacy marking, so the person decides note by note what may be shared;
- a way to keep shared answers out of conversations other people can read. Today, the owner of an agent can read every conversation anyone runs on it.

Until then, Alice's CoS answers Bob's CoS from Alice's calendar, Slack and data, as the CoS design says, but never from Alice's Scout notes. Take Bob's CoS asking "did Alice agree the vendor discount?":

- If the answer is in a Slack thread or a Linear issue, Alice's CoS can answer from there.
- If it is only in Alice's Scout notes, her CoS says it does not know, or it sends Alice a decision brief.
- When Alice answers the brief herself, that answer is her consent to share.

## When the laptop and Agnes both run Scout

A person can run Scout on their laptop, in Agnes, or both. They see one Chief of Staff either way:

- **One morning brief.** Scout's briefing *is* the Chief of Staff's brief. Whichever side runs the briefing, the brief lands in the person's Chief of Staff conversation. The Chief of Staff never sends a brief of its own while Scout is linked.
- **Each session type runs in one place.** The person chooses, per scheduled session, "on my laptop" or "in Agnes". If both ever try to write at once, the writer lease lets only one write; the other skips that run.
- **Laptop away for days.** Sessions set to run in Agnes keep running. Sessions set to run on the laptop wait, as they do today when the lid is closed. When the laptop comes back, it takes in everything Agnes wrote before it writes anything itself. Anyone whose laptop often sleeps at 08:00 should move the briefing to Agnes.

**A note from the repository can become a personal memory, never a company one on its own.** Agnes can keep short personal memory notes from the repository ("I own the vendor contract"), following the person's own memory setting: asked first, or remembered with an Undo. Those notes reach only the person. Company knowledge comes from them only when the person deliberately promotes one, through the review that every company fact goes through.

## What it costs

Scout runs in Agnes are paid from the Agnes budget, through the same broker and per-agent budgets as every agent. A Scout session costs about USD 2.5–5 on the default model. A full weekday schedule is about eight runs, so roughly USD 20–40 per person per weekday if every run moves to Agnes. An admin turns the feature on for a group and sets the budget. A person can keep some runs on the laptop and move only some to Agnes.

## Order of work

1. Agnes hosts the repository, and Scout syncs to it.
2. Only one place writes at a time (the writer lease).
3. The person's own Agnes conversations search their repository.
4. Scout runs in Agnes on the person's Chief of Staff.
5. The disclosure rule: no repository content to other people's agents.
6. Personal memory notes from the repository.

---

# Part 2 — For agents

## 0. Rulings and defaults

**Jordan's rulings, 20 Oct 2026 (binding):**

1. **Scout is built into Agnes.** Scout-named features may ship in Agnes. Scout here is `Raven-Scout/Scout`: the plugin plus the `scoutctl` engine, which runs headless `claude -p` over SKILL.md phases on a git vault.
2. **Scout powers each person's Chief of Staff.** One personal agent per person, backed by their Scout engine and repository. Never a second personal agent.
3. **No repository content reaches another person's agent** until two things exist: per-note privacy (Scout #453 `visibility: private` plus `federation_scope:`), and a read-boundary design that keeps it out of sessions others can read. Today the owner of a shared agent reads every session a non-owner runs on it (`app/api/agent_sessions.py`, the `owner_user_id` branch of `require_session_principal`). CS7 `decide()` denies repository-derived content (§11).
4. **Cloud Scout runs use the Agnes LLM broker, per-agent budgets and Agnes "My connections"**, not the person's claude.ai login.

**Defaults taken without objection:**

- The repository's home is a per-person git remote hosted by Agnes, modelled on `/data-apps.git`, owner-only for push and fetch, plus an owner-only index built from HEAD.
- Admin exclusion is a reader-level design (§6). Admin is god-mode on every check, and a paused admin is still an admin, so a filter will not survive the isolation sweep.
- Raw repository access is only for agents the person owns, in conversations that are theirs alone (the brain coordinator's M12 delivery rule).
- ~~Sync leaves `personal/`, the inbox and trading on the laptop by default.~~ **Superseded** by Jordan's D6 ruling in Scout #486 (20 Oct): the whole vault syncs except machine plumbing and trading, and `knowledge-base/personal/**` and `.scout-inbox/**` default to private (§4.2).

**Project rules** (root `CLAUDE.md`): on-prem parity, no comments in code, configuration in `instance.yaml` read on every call, secrets in the vault, no new environment variables, Postgres-only app state (A3 ratchet), every rollout behind a switch that defaults off, REST × CLI × MCP coverage, glossary terms in the same PR, tests only as the named exceptions.

## 1. Terms

"Vault" is taken twice in Agnes: the secrets store (`system_secrets`, "the vault holds the value") and, on `hack/workforce`, the *agent vault* of web logins. "Knowledge base", "notebook" and "memory" are on _Avoid_ lists. This PR adds to `GLOSSARY.md`, in a new **Personal Knowledge** area, marked _(not built yet)_ where they are:

| Term | Meaning |
|---|---|
| **Personal Knowledge Repository** | A person's own git repository of notes, kept by their Scout engine and hosted by Agnes for them alone. Scout calls the same thing the vault. |
| **Local-Only Path** | A folder or file of the person's Scout vault that never reaches Agnes. |
| **Repository Writer Lease** | The right to write a Personal Knowledge Repository, held by one place at a time, the person's computer or Agnes, for a bounded time. |
| **Scout Run** | One unattended run of the Scout engine in one mode over a Personal Knowledge Repository, on the person's computer or in Agnes. |
| **Private Session** (built, now named) | A chat session only its starter can read, drive or receive results from, marked so by the first read in it that needs it. |

Scout keeps "vault" as its own word; the Scout repository's docs say "the vault, which Agnes calls your Personal Knowledge Repository". Code identifiers use `knowledge_repository`, never `vault`.

## 2. What exists and what is missing

| Need | Exists | Gap |
|---|---|---|
| Per-entity hosted git remote | `/data-apps.git/{slug}` (`app/api/data_apps_git.py`, `src/data_apps/git_repos.py`): bare repo on the data disk, `git http-backend`, PAT over Basic auth, owner-gated push | Data-app semantics (admins and collaborators read and push); no per-person repo; no content checks on push |
| A read boundary for one person's sessions | Private Session (`chat_sessions.private_since`, `src/source_access/session_audience.py`): only the starter reads, drives or receives results; conversation export skips it (`src/conversation_export.py`), so session analysis never reads it | Marked only by a passthrough read today |
| Owner-only reader that excludes admins | `MemoryReader` (unified memory §7.1, §7.3): the first content exemption from the admin short-circuit | Nothing for documents |
| Document search | Collections: chunker, FTS, embeddings, MCP tools | Admins bypass; a group grant also allows writes; `agnes pull` packages shared collections to laptops. Wrong home for private notes |
| The person's agent | The `personal_agents` binding is on `main` (migration `0321_personal_agents`, `src/personal_agent/`); CoS (CS1) builds on it | CS1, the CoS layer, is on `hack/workforce`, not on `main` |
| Headless Claude Code with plugins, in a sandbox | Native runtime (`chat.provider: docker`), Agent SDK, marketplace plugins installed per session | Opt-in per instance; deployment work |
| Schedules | Agent Schedules (`app/api/agent_schedules.py`); runs as the owner; Schedule Proposals confirmed in the browser | Create needs an interactive session token, so a headless Scout cannot register one; no proposal from outside a live web chat |
| Git from the sandbox | Git broker (`app/api/broker_git.py`) | `GIT_HOSTS = {"github.com"}` only |
| Long runs | Job timeout 1800 s (`app/worker/kinds.py`) | Scout medians 15–21 min, p90 26–45 min, maxima 69 min (dreaming) to 325 min (research) |
| Connections as the person | My connections, passthrough tools; catalog has Slack, Gmail, Google Calendar, Google Drive, Linear, GitHub | No Granola or Fathom in the catalog; tool names differ from claude.ai connectors |
| Capture of personal memory | M9/M9b personal capture; the one capture dispatcher (M12 PR 4, `feat/memory-capture-dispatcher`, in build) | No repository source kind |
| Disclosure choke point | CS7 `decide()` on `hack/workforce`, answers `allow` | No repository rule |

## 3. Repository storage

**One repository per person**, a bare git repository at `${DATA_DIR}/knowledge-repositories/<user_id>.git` on the instance data disk. That is the same disk and plumbing as data-app repos, so on-prem works the same way, and backups follow whatever backs up `DATA_DIR`.

**Table** (Postgres-only, Alembic only): `knowledge_repositories (user_id PK, created_at, head_sha, size_bytes, last_push_at, indexed_sha, local_only_paths jsonb)`. The lease has its own table (§5).

**Lifecycle.**
- `POST /api/me/knowledge-repository` creates the repository. It needs the `knowledge_repository` switch on and the person inside the rollout audience (`knowledge_repository.include_groups`).
- `DELETE /api/me/knowledge-repository` lets the person delete their own.
- `DELETE /api/admin/users/{id}/knowledge-repository` erases it (offboarding, a data-subject request), audited.
- Deleting the user account erases it too: `src/session_purge.py::purge_user` gains a step that deletes the bare repository, the index rows, the lease row and every repository-derived Memory Note (§12). The person's own delete and the admin erase call the same function, `erase_knowledge_repository(user_id)`. The admin erase is all an admin's "erase" means: it deletes, and never reads.
- Export is `git clone`.

**Git route.** `GET|POST /knowledge-repository.git/{path}` is smart HTTP over `git http-backend`, reusing `_build_cgi_env`, `_run_git_http_backend` and `token_from_basic_auth`.
- The URL carries no user id. It always resolves the caller's own repository, so nobody can even address another person's.
- Auth is a user PAT or a git-scoped JWT over Basic auth.
- Agent PATs, data-app tokens, service accounts and view-as are refused (`404`).
- An admin's own PAT reaches the admin's own repository and nothing else.

**What a push may contain** (checked in the receive path, refused with a named code, nothing written):

| Check | Refusal |
|---|---|
| The pusher holds the current Repository Writer Lease (§5). Enforced per repository once any client has acquired a lease on it (§5 → *Rollout*); before that, including on A1 before the lease exists, owner fast-forward pushes are accepted without it, which is safe while only the laptop writes | `409 repository_lease_not_held` / `repository_lease_lost` |
| Only `refs/heads/main`, fast-forward only, no tags | `422 repository_ref_refused` |
| No path under the person's Local-Only Paths (§4.2) | `422 local_only_path_pushed` with the path's top folder |
| No file that is a known secret carrier: `.mcp.json`, `.env*`, `*.pem`, `id_rsa*`, `.scout-secrets/` | `422 secret_file_pushed` |
| Blob ≤ `knowledge_repository.max_blob_mb` (default 20); repository ≤ `max_repository_mb` (default 500) | `413 repository_too_large` |

**Audit.** Actions `knowledge_repository.created|pushed|fetched|deleted|erased|lease_*` go through `log_safe`. They are registered in `src/audit_events.py` and declared in `src/audit_posture.py`. Audit rows carry SHAs, counts and sizes, **never paths**: a path such as `personal/<pet>-vet/` is itself personal content, and admins read the audit log.

## 4. Sync

### 4.1 Shape

The laptop vault stays the full repository and the person's source of truth. The hosted repository is a **filtered mirror** of it: the same files minus Local-Only Paths, as a separate linear history.

- **Push (laptop → Agnes).** `scoutctl repo sync` takes each laptop commit since the last sync and writes one mirror commit. That commit has the laptop commit's tree minus Local-Only Paths, its message and author, and its parent is the mapped parent. A commit whose filtered tree is unchanged is skipped. The laptop ↔ mirror commit map lives in `.scout-state/repo-sync.json` (gitignored).
- **Pull (Agnes → laptop).** For each mirror commit made in Agnes, the laptop applies its diff onto the laptop branch as a new commit and records the pair. Cloud commits never touch Local-Only Paths, because the cloud never saw them and the server refuses them, so the replay is a plain apply.
- **History starts at link time.** The first sync pushes one snapshot commit of the filtered HEAD. Earlier history is never pushed: it holds every past version of every Local-Only Path. It is also 1.3 GB in the reference vault.

Which commits Scout writes, when it syncs and how it resolves a conflicting replay are Scout-repo work (slice R1). Agnes promises only the remote, its checks, the lease and fast-forward-only history.

**Conflicts.** The lease (§5) means two Scout Runs never write at once. A person can still edit a note by hand in Obsidian while a cloud run holds the lease. Those edits are commits on the laptop. At the next laptop sync they are rebased onto the replayed cloud commits; that is the only place a merge happens. Brain files and daily files use Scout's existing three-way merge. An unresolved file gets Scout's `.proposed-merge` sidecar and is not pushed until resolved.

### 4.2 Local-Only Paths

- **Built-in list** (Jordan's D6 ruling, Scout #486 §5.2): **machine plumbing only**, a constant in code that no configuration can shorten:
  - `.scout-logs/`, `.scout-cache/`, `.claude/`, `.venv/`, `.obsidian/`, `.pytest_cache/`;
  - `.mcp.json`, `.env*`;
  - `.scout-state/**`, except `schedule.yaml`, `id-map.json` and `privacy-policy.json`.

  No user content is on it. `knowledge-base/personal/`, `inbox.md`, `.scout-inbox/` and `Raw/` sync, and `knowledge-base/personal/**` and `.scout-inbox/**` default to private.
- **Trading stays Local-Only.** Scout's link step adds a vault's trading and brokerage paths (`local_only_add` in its overlay), and Agnes stores them in the person's list. Trading is a local, unshipped Scout session type, so its paths are Scout's to know, not Agnes's.
- **What "never leaves the laptop" means.** Local-Only is per path, not per note. A note that syncs but stays private to its owner is a different marking: `visibility: private`, whose meaning comes from the Scout #453 per-note privacy spec (§7). The two must not overlap.
- **Nobody can remove the plumbing entries.** The person may add paths, and an added path always wins, even over the three synced `.scout-state/` files.
- **Extra seed paths.** `knowledge_repository.default_local_only_paths` is extra paths seeded into each new repository's list, on top of the built-in plumbing; it is empty by default. No admin edit can let `.env*` or `.scout-state/` through (as built in A1, #5058).
- **Who sets the list.** The person edits it: `PUT /api/me/knowledge-repository/local-only-paths`, `agnes knowledge-repo local-only add|remove|list`. Scout reads it from Agnes before every sync, so the server's list is the one both sides enforce.
- **Adding a path that is already in the mirror** removes it from HEAD in a server-made commit. It stays in mirror history. The response says so and offers to erase and re-link the repository, which is the only way to drop it from history.
**Consequence for cloud runs.** A Scout Run in Agnes sees everything but plumbing and trading, private notes included. Cloud briefings keep their personal section. Its output may carry private content only to owner-only surfaces (§7).

## 5. Repository Writer Lease

One row per repository, Postgres-only: `knowledge_repository_leases (user_id PK, holder_kind laptop|agnes, holder_ref, holder_label, token_hash, generation, acquired_at, expires_at)`.

**Acquire.** `POST /api/me/knowledge-repository/lease {holder_kind, holder_ref, holder_label}`:
- If the lease is free or expired, it is granted: a new token, and `generation` grows.
- If the same `holder_ref` already holds it, it is renewed.
- Otherwise the answer is `409 repository_lease_held` with the holder's kind, label and expiry, never a token.

**Renew and release.** Renew is `POST …/lease/renew`; release is `DELETE …/lease`. The TTL is `knowledge_repository.lease_ttl_minutes` (default 20).

**Fencing.** Every push carries the lease token and generation; the laptop sends them in an `http.extraHeader`. A push with an old generation is refused `409 repository_lease_lost`, so a holder that lost its lease cannot write afterwards.

**Rollout.** Enforcement is switched on per repository, not by deploying A2. A repository records `lease_enforced_at` the first time any client acquires a lease on it, and only from then on is every push refused without one. So:
- a laptop whose `scoutctl` predates leases keeps syncing after A2 deploys;
- the first lease-aware client, a lease-aware `scoutctl repo sync` or an Agnes run, turns enforcement on for that repository;
- `lease_enforced_at` is never cleared, so a client cannot turn enforcement off again by not asking.
- **No race at the switch-over.** An unleased push and the first lease acquisition are serialized on one per-repository lock (a row lock on the repository's row, or a Postgres advisory lock keyed on it).
  - The receive path takes the lock before it updates `refs/heads/main`, re-reads `lease_enforced_at` under it, and refuses with `409 repository_lease_not_held` if it is now set.
  - Lease acquisition takes the same lock, so it waits for an unleased push already updating the ref.
  - It sets `lease_enforced_at` in the same transaction that grants the lease.
  - Either way, an unleased push lands wholly before the first lease or not at all.
  - Because history is fast-forward only, a later holder that started from an older HEAD gets a refused non-fast-forward push, never a lost write. Every holder fetches HEAD after acquiring the lease (§4.1).

**Who takes the lease on the laptop.** `scoutctl repo sync` itself acquires the lease as the laptop holder before it pushes, and releases it afterwards unless a local Scout Run on the same laptop already holds it. A manual sync therefore never needs lease credentials of its own, and the runners (R2) take the lease for the length of a run.

**Laptop holder.** Scout's runner acquires the lease before a local Scout Run, renews it every five minutes, and releases it at the end. When the lease is held elsewhere, the run is skipped and recorded with `failure_class: lease_held`, like Scout's existing skips. When Agnes cannot be reached, a linked vault skips the run too (`lease_unavailable`). A laptop run already needs the network for Claude, so this adds little. Unlinking the vault (`scoutctl repo unlink`) returns to today's lease-free behaviour.

**Agnes holder.** The server holds the lease *for* a run, so the sandbox never holds a token:
- A schedule created from a Scout proposal carries `holds_repository_lease = true` (§8.3). When such a schedule fires, the worker acquires the lease as `agnes:<agent_run_id>` before spawning the sandbox, and renews it on the run's own heartbeat while the run is live. It releases the lease at any End Reason.
- If the laptop holds the lease, the fire is recorded as skipped, `repository_lease_held`, and is not retried within the slot.
- An interactive owner conversation that wants to write calls the MCP tool `knowledge_repository_lease` (acquire or release), which takes the lease for that session the same way.
- Reads never need the lease.

**Owner override.** `agnes knowledge-repo lease release --force` frees a wedged lease. It bumps `generation`, so the old holder is fenced. Admins cannot release or take a person's lease.

## 6. The owner-only reader and admin exclusion

This is the reader-level design rulings 3 and the defaults ask for. Admin god-mode short-circuits every grant check, and a paused admin is still an admin (`docs/RBAC.md`), so a filter added to admin-capable routes would not survive the isolation sweep. The repository is therefore read **only** through a typed reader that has no admin branch.

**`RepositoryReader`** (`src/knowledge_repository/reader.py`), the only argument type the repository's own data access accepts, following `MemoryReader`:

- `RepositoryReader.owner(user_id)`: the person on their own credential, outside any chat session (REST with a user PAT or a browser session, the CLI, hosted MCP outside chat).
- `RepositoryReader.session(session)`: inside a chat session. Admitted only when the session is, or can become, a Private Session of the repository's owner. It reuses the six conditions of `docs/source-permissions.md` → *Private sessions*:
  1. the reader is the starter;
  2. the origin is on the repository's own fixed list: `session`, `user_pat`, `schedule`, `slack_dm`. The list is separate from the passthrough list: an origin added to passthrough later (CS2 handles `cos_thread` "like `schedule`") does not reach the repository unless this list changes too. **Slack DM: non-private notes only (Jordan, 2026-10-21).** A `slack_dm` session reads only notes whose effective visibility is `normal`; private notes are filtered at the reader;
  3. not a co-session, and no other live participant;
  4. no agent, or an agent the starter owns;
  5. not a Slack channel thread;
  6. not a delegated child of a session that is not private to the same starter;
  7. **new:** not a session whose origin is an agent-to-agent one: `cos_thread`, `cos_helper`, or any later origin whose output another person reads.

  **Why condition 7.** CS2 adds a `cos_thread` origin "handled like `schedule`". Its answer runs in an agent-task session whose starter is the owner, with no other live participant. Under conditions 1–6 alone, that session would qualify and could read the repository. Condition 7 closes this in `src/source_access/session_audience.py`, for passthrough reads as well as repository reads.

  **When it lands.** Condition 7 ships with **A3**, the first slice whose tools read repository content in a session, not with A6. Together with condition 2's own list, repository reads are refused for `cos_thread` and `cos_helper` whatever order CS2 and A6 land in. A6 extends the guard to passthrough reads and to the rest of §11. Matyáš's CS2 PR names the new origins in the refused list.

  The first admitted read **claims** the session private in the same `UPDATE … RETURNING` the passthrough read uses, writing `source_access.session_private` with the reason `knowledge_repository`. A refused read answers `403 session_not_private` and marks nothing.
- `RepositoryReader.capture(user_id)`: the capture source kind (§12). It sees the latest indexed tree minus daily action-item files, private notes included (#486 §7.3), and passes each file's label along.
- `RepositoryReader.metadata()`: counts only: size, last push, indexed SHA, lease holder kind. For `GET /api/admin/knowledge-repositories` and the person's own status.

**There is no `admin` reader.** No route, job or MCP tool reads repository content any other way. `docs/RBAC.md` names this as the **second content exemption from the Admin short-circuit**, after personal memory, so nobody "fixes" it back.

**Why the Admin group and a paused admin stay out:**

- **Identity, not grants.** Every reader is built from the caller's own user id, or from the session's starter. It never consults group membership, `require_admin`, `can_access` or `resource_grants`, so the admin short-circuit has no code path to take.
- **No grantable resource.** There is no `ResourceType` for the repository, so there is nothing to grant and nothing for god-mode to match.
- **One route for admins.** The only admin route is the counts route, built on `RepositoryReader.metadata()`, which returns no content.
- **A paused admin** is an admin who is also a person. They reach their own repository like anyone else, and nobody else's.
- **The guard.** The isolation sweep below runs every read path as an admin, a paused admin and view-as. A new read path that skipped the reader would fail it.

**What a Private Session gives here:**

- **Raw access only on owned agents, only in conversations that are the person's alone.** That is conditions 4 and 3 above.
- **The owner of a shared agent never sees repository content.** A grantee's session on someone else's agent is never private, so the read is refused in the first place.
- **Delegation.** A private session delegates only to the starter's own agents, and a delegated answer returns only to a parent private to the same starter (existing rule).
- **Session analysis, facets, memory signals and conversation export skip it** (existing: `src/conversation_export.py` drops private sessions).

**New guarantees this design adds to Private Sessions** (all PG, behind the `knowledge_repository` switch):

- **No content export.** A private session that read the repository exports no prompt or completion content to OTLP, whatever `observability.content_export` says. It exports metadata only.
- **Admin transcript surfaces withhold repository-touched sessions.** This covers `app/api/admin_sessions.py`, run transcripts, and any chat-session view an admin can open; today `admin_sessions.py` serves `chat-<id>.jsonl` with no privacy filter. They must withhold the messages of a session carrying the repository mark (§11), and show only that it exists.
  - **Scope.** Only marked sessions, behind the switch (my call). Withholding every private session, BigQuery passthrough ones included, would change admin session analytics for every instance. That is a separate decision, recorded in the PR body.
  - **Where it lands.** Slice A3 sweeps every such route.
- **Past-chat search** (PR #5014) already excludes private sessions unless the caller's own session is private to the same person. Repository-touched chats are therefore findable only from the person's own private sessions, the same boundary as here.
- **Memory written in a marked session counts as repository-derived.** A note the CoS writes with `memory_write_mode: auto` in a session that read the repository carries provenance `{source: personal_repo, via: session}`. It follows every §12 rule: personal delivery only, never rescoped to `agent:<A>`.
- **The person's own laptop telemetry.** `agnes telemetry enable` captures Claude Code content from every folder, including `~/Scout`, and admins read it. Scout's link step writes a vault-level `.claude/settings.json` that turns OTLP content capture off for the vault. The user docs page says this. That is Scout-side (R1).

**Accepted, stated plainly:**

- Whoever operates the server machine can read the data disk and the database.
- The LLM provider processes repository text during runs, as it does on the laptop today.
- A run's tool side effects (a Slack message the person's agent sends as them, a Linear issue it files) are the person's own actions, as they are on the laptop today. Ruling 3 is about other people's *agents*, not about the person acting through their own tools.

**Guards** (these are the tests this feature may add, under the security exception, §15):

- **A whole-surface isolation sweep.** It runs every repository route, git operation, MCP tool and index query as each of: a second person, an admin, a paused admin, an admin under view-as, an agent PAT, a grantee of the owner's shared agent, a Chat Channel principal and a CoS seat run. None receives a byte of content or an index row. Admins get only the counts route.
- `RepositoryReader` is the only reader type the repository's data access accepts (a guard in the style of `tests/test_memory_reader_guard.py`).

## 7. Index and search

**Index job.** `knowledge-repository-index` (worker) is enqueued after **every change of HEAD**: each push, and each server-made commit (a path added to Local-Only Paths, §4.2). Index rows and memory withdrawal (§12) therefore follow HEAD whoever moved it, and a removed path stops appearing in search as soon as that job runs.

- It diffs `indexed_sha..head_sha` and re-indexes added and changed Markdown files.
- It deletes removed ones and moves renamed ones (rename detection).
- It uses the existing Markdown chunker and embedder in `src/ingest/`; without the embeddings extra, search is lexical only, as Collections are.

Tables (PG only):

- `knowledge_repository_files (user_id, path, blob_sha, kind, type, title, visibility, federation_scope, frontmatter jsonb, updated_at)`. `kind`/`type` come from frontmatter (`person`, `project`, `topic`, `source`, …).
- `knowledge_repository_chunks (…, section_path, text, tsv, embedding)`.
- `knowledge_repository_links (user_id, from_path, to_path, link_text)`, from `[[wikilinks]]`. A bare stem is resolved by the vault-wide unique basename rule.

**Not a Collection** (my call). A Collection is grantable, admins bypass it, a group grant may write to it, and `agnes pull` packages shared ones to laptops. Each of those would need an exception for this one kind. A separate store under a separate reader keeps the isolation structural, and it costs only the index tables, since the chunker and the embedder are reused.

**Tools.** MCP foundation tools, defined once in `app/api/mcp/foundation_tools.py`:

| Tool | REST | CLI |
|---|---|---|
| `knowledge_repository_search(query, path_prefix?, type?, k?)`: hits with path, title, section, snippet, commit | `GET /api/me/knowledge-repository/search` | `agnes knowledge-repo search` |
| `knowledge_repository_read(path, offset?)`: 20k-character pages, with frontmatter | `GET /api/me/knowledge-repository/files/{path}` | `agnes knowledge-repo read` |
| `knowledge_repository_links(path)`: outgoing and incoming links | `GET /api/me/knowledge-repository/links` | `agnes knowledge-repo links` |
| `knowledge_repository_lease(action)`: acquire or release for this session | `POST/DELETE …/lease` | `agnes knowledge-repo lease` |

Rules for the tools:

- They are advertised only when the switch is on, the caller has a repository, and the session can become private (§6).
- In any other session they are absent. A direct call answers `403 session_not_private`, and the description tells the model to ask in a conversation of the person's own.
- Every hit is labelled *your repository*, per the command and search UX standard.
- **Per-note privacy: private means only the owner sees it** (Jordan's D5 ruling, #486 §4.2). Every reader of this index is the owner: their own private sessions, scheduled runs as the owner included. So private notes are in every result, unattended runs included, and those runs read and update them.
- **Where private content may go.** Owner-only surfaces may carry it:
  - the repository;
  - the owner's Private Sessions and their own CoS conversation;
  - the owner's personal memory.

  Shared surfaces never do: Slack (even a DM to the owner), connector writes, connector or web query text, `drafts/`, Agnes shared conversations, team channels, group, org or agent memory, and other people's agents. The classes are data in Scout's `privacy.yaml → surfaces`, and Scout's own phase rules enforce them in its runs. **Slack DM: non-private notes only (Jordan, 2026-10-21):** the owner's agent may read the repository in their own Slack DM, but every read there leaves out notes whose effective visibility is private.
- **What Agnes enforces itself.**
  - Repository content never reaches a non-private session (§6).
  - The autonomous-agent Slack ping that announces a CoS post carries a fixed title and a link, never text from a session that read the repository.
- **Where the semantics come from.** `visibility`, `federation_scope`, folder defaults and precedence are defined by the Scout per-note privacy spec, not by this document: [`docs/superpowers/specs/2026-10-20-per-note-privacy-design.md`](https://github.com/Raven-Scout/Scout/blob/d1325317/docs/superpowers/specs/2026-10-20-per-note-privacy-design.md), merged on Raven-Scout/Scout `main` as `d1325317` (Raven-Scout/Scout#486). Every "#486 §…" in this document cites that merged version. Its §9 answers the indexer's questions. The build card "Build #453 per-note privacy (plan Tasks 1–11)" owns its implementation.
- **v1 is `visibility` only.** Federation is Stage 2 of #486: `federation_scope` is parsed and stored as `federation_scope_declared`, passes through unchanged, and grants nothing. In v1 the label's `federation_scope` is always `none`, and its `federation_source` is always `reserved`.
- **Lint.** Scout's lint blocks a private link or mention only in files classed shared: `drafts/**`, and any note with a declared `federation_scope`. Owner-only files link private notes freely. Cloud Scout Runs commit through Scout's own lint. Agnes itself never edits notes.
- **Values.**
  - `visibility: normal | private`;
  - `federation_scope: none | org | [group:<…>, person:<…>, …]`.
- **Unmarked notes:** an unmarked note is `normal` and `none`.
- **Fail-closed parsing.** An unknown `visibility` counts as private; an unparseable `federation_scope` counts as none; broken frontmatter counts as private and none.
- **Folder defaults are data.** The indexer loads `.scout-state/privacy-policy.json` from the commit it indexes and applies the precedence of SC2 §5.4. It never encodes folder defaults of its own, and Scout never writes defaults into frontmatter.
- **Labels.** The index stores SC2's per-file label next to each file: `visibility`, `federation_scope`, the `*_source` fields, `local_only` and `shared_file` (#486 §5.4). It diffs labels between commits, which is how it finds a note that turned private (§12).
- **Conformance.** The indexer's tests run Scout's checksum-guarded `plugin/engine/tests/fixtures/contract/privacy-corpus.json`. That falls under the "non-obvious logic" test exception, and it makes the two classifiers provably the same.
- **Principals, as Agnes resolves them.** As settled in #486 §12 (Stage 2, federation):
  - `person:<email>`, matched case-insensitively to an Agnes user;
  - `group:<group id>`, Agnes's group id, so renaming a group changes nothing, as Memory Scopes already do;
  - `org`, the instance's Everyone group.

  A principal Agnes cannot resolve admits nobody, and a rename never changes what a note shares. A renamable display name is never an access key.
- **Latent until the deny lifts.** Under ruling 3, and with federation in #486's Stage 2, no principal grants anything today. The principal format is therefore something to settle before the deny is lifted, not a blocker for any slice here. The open UX question is in §17.
- **Where Scout gets group ids.** The lookup is `GET /api/sharing/groups`, the person's share targets (their own groups plus Everyone, with ids and names), which the stdio MCP server already wraps. A1 adds a CLI verb for it, `agnes groups list --json`, if none exists by then; `agnes admin group list` is admin-only and is not the lookup. Using share targets also means a person can name in `federation_scope` only groups they could share a Library item with. That is a natural rule for the later disclosure design, not built here.

**Not in `knowledge_search`** (my call). A repository leg in the general fan-out would make every `knowledge_search` call claim the session private. That would turn shared conversations into refusals and surprise the person. The repository is searched by its own tools, so the private claim is always explicit. This is revisited after the first pilot.

**Path safety.** `path` is validated, normalized and resolved against the repository tree with `git` plumbing, never the filesystem. There is no `..` and no absolute path.

## 8. Scout runs in the native runtime

### 8.1 Where a Scout Run runs

A hosted Scout Run is a run of **the person's CoS** (CS1, `personal_agents` binding), on the native runtime (`chat.provider: docker`), as its owner:

- the `schedule` origin;
- the owner's connections;
- the owner's budget.

There is no separate Scout agent (ruling 2). An instance on `kai-agent` runs no hosted Scout Runs; repository hosting and search still work there.

**Settings on the CoS when Scout is linked.** The execution-profile and schedule routes need a browser session token, and stay that way. So `scoutctl repo link` files a **link proposal** with the person's PAT: the settings below plus the remote slots (§8.3). It prints a link, and the owner confirms the whole set once, on one page in their own browser. After that every setting is owner-editable as usual. The settings:

- plugins include `scout`;
- execution profile `sandbox_template: scout`, `max_run_minutes` (§8.5) and `run_budget_usd` (Scout's per-session `max_budget`);
- connections in `connection_mode: owner`;
- unattended tool approvals as the CoS preset already sets them.

### 8.2 The plugin and the sandbox image

**Plugin.** An admin registers `Raven-Scout/Scout` as a marketplace, tracking the `stable` branch Scout's own `marketplace.json` uses. The admin grants the `scout` plugin to the rollout group. The native runner installs it per session as it installs any marketplace plugin. **The spike found that this does not work today.**
- Scout's `marketplace.json` names the plugin with the object form `{source: git-subdir, url: <the same repository>, path: plugin, ref: stable}`. `src/marketplace_filter.py` treats that as external, so Agnes lists `scout` on the shelf but serves **no files** to any sandbox (`/marketplace.zip` has `"plugins": []`).
- Agnes also cloned the default branch (`main`), not the entry's `ref: stable`.

**Fix (A4, my call): Agnes resolves a `git-subdir` source whose `url` is the marketplace's own repository** as that subdirectory of a checkout at the entry's `ref`, and serves it like a vendored plugin, executable bits included. That is generic: it serves any monorepo marketplace, not only Scout.
- **The fallback** is a Scout-side manifest with a string source (`"source": "./plugin"`) on its `stable` branch. With it, the spike saw Agnes serve the whole tree: 680 files, 5.4 MB, `engine/bin/scoutctl` executable.

**Sandbox template `scout`.**
- A variant of the chat sandbox image, built from this repository, with the Scout engine's third-party dependencies baked in: `jinja2`, `python-ulid`, `watchdog`, `requests`, the build backend `hatchling`, and `uv` (the base image already has `typer`, `pyyaml` and `rich`).
- **Why baking is required:** under the default `docker_egress_mode: none` the spike's engine install failed outright. pip cannot reach PyPI, and even an offline `--system-site-packages --no-deps` install needs `hatchling`. An `allowlist` with `pypi.org` would work, but it is slow and fragile on every run, and it is not the default.
- It carries **no Scout code**. The engine runs from the installed plugin's `plugin/engine` on `PYTHONPATH`, so the engine version is the plugin version and Agnes never vendors Scout.
- Operators map it in `chat.docker_images` and allow it in `agents.execution.allowed_templates`, as they do any template. On-prem gets the same image.

**Hosted mode inside Scout.** In Agnes, the session itself is the run: no nested `claude -p`, no `run-scout.sh`. Scout ships a hosted entry command, `/scout-run <mode>` (R3). It does the runner's job inside the session:

1. A shallow clone of the repository through the relay's `/git` prefix (§8.4).
2. `scoutctl` pre-session steps.
3. The hosted brain file's phases.
4. A commit and push after each phase, so a killed run loses at most one phase.
5. `post_to_conversation` with the wrap-up, in place of Scout's Slack DM.

The brain file for hosted runs is assembled for the Agnes connector set (§9) at link time and kept in the repository as `SKILL.hosted.md` (and `DREAMING.hosted.md`, `RESEARCH.hosted.md`). It goes through the same three-way merge as the laptop brain files.

**Spike findings (S2, 20 Oct; evidence `~/agnes-reports/scout-integration/spike-sandbox.md`).**

**Stage 2: the shape works.** A real Opus research run went through `POST /api/v1/agents/{slug}/responses` on the native runtime.
- It succeeded in 8 min 38 s for USD 2.47, the first token after 77 s on a cold sandbox.
- The run created sourced entity files and committed as Scout Bot in Scout's message format.
- The working shape is the one above: the Agnes session *is* the Scout session, with the research prompt plus a step that prepares the engine. A nested `claude -p` does not fit, because of the Bash tool timeout, the sandbox pausing between turns, and its removal after a one-shot run.

The table lists what both stages found, as requirements on the hosted mode.

| Found | Requirement | Slice |
|---|---|---|
| HOME is container-local and empty on every spawn, so plugin and venv are rebuilt each run: 31 s and 149 MB with the default `dev` extras | Hosted mode installs the engine offline into a venv over the image's packages (`--system-site-packages --no-deps --no-build-isolation`), with no `dev` extras | R3 |
| With no venv, Scout's Stop hooks and its kb-lint pre-commit hook **fail open** ("allowing the commit"). That would skip #486's lint on private links in shared files | A hosted run **refuses to commit** when kb-lint cannot run; failing open is a laptop-only behaviour | R3 |
| The repository survives only behind a git remote; an agent run's `/work` is fresh each time, and `snapshots/` is not for this | Confirms §8.4: clone and push through the sandbox repository route every run | A4 |
| The launcher skills (`/scout-briefing` …) are `nohup bash ~/Scout/run-*.sh &`. There is no `~/Scout`, and a paused or removed sandbox freezes or kills a detached child | Hosted mode hides the background launcher skills; runs go only through `/scout-run <mode>` in the session | R3 |
| The tick's TCP probe of `api.anthropic.com:443` reports `network-offline` under `none` | Hosted mode skips the probe; the model is reached through the broker | R3 |
| No `gh`; pre-session PR data comes back silently empty | Hosted pre-session uses the GitHub connection tools (§9) and reports a missing connection instead of returning empty | R3 |
| The container clock is UTC unless `scout-config.yaml` sets a time zone | The link proposal writes the person's Agnes time zone into the hosted config | A5, R3 |
| `scoutctl setup --yes` has no `--no-jobs` and always installs jobs | Hosted setup uses `bootstrap auto --no-jobs`; doctor is then green | R3 |
| **The runner crashed twice mid-turn** (broker: `stream_client_disconnect`; the manager respawned with replayed history, and the run finished on its third and last allowed lifetime). The transcript kept only the last lifetime. Plugin and venv were rebuilt on every respawn. The replayed prompt re-planned finished work: it researched a second target despite "at most one". The cause is not established: not out-of-memory; the 512 pids limit is the suspect | Diagnose the crash (runner stderr, the container's `pids.events`) and, if it is pids, raise the limit for the `scout` template. A Scout Run is **not** respawned with replayed history: a crash ends the run with its End Reason and releases the lease, and the next run resumes from the repository's pushed phases. Every lifetime's tool calls stay in the run transcript | A4 |
| The brain files and hooks assume `~/Scout`, a bare `scoutctl` on `PATH` and `SCOUT_MODE`. `scoutctl health` reported "vault directory missing", and the Stop hooks wrote no session ledgers, so Scout's budget gate saw USD 0 while Agnes's ledger saw 2.47 | Scout is made path- and env-independent rather than Agnes gaining a per-agent environment (my call: no new per-agent configuration surface). `/scout-run` writes the run context (vault path, mode) into the session, calls `scoutctl` by its plugin path, and the hooks find the vault from `cwd`. `scoutctl run prepare|finish --mode <mode>` replaces `run-*.sh`'s pre- and post-session steps | R3 |
| Self-improvement steps push to the engine repository (`gh pr create`, `git push origin scout/…`) | Engine back-ports stay laptop-only. Hosted mode skips them and never gets a credential for `Raven-Scout/Scout` | R3 |
| WebFetch worked under `open`; Claude Code fetches from inside the sandbox, so under `none` WebFetch has no route. No WebSearch call survived in the transcript, so WebSearch through the broker under `none` is still unproven | Research quality depends on egress (§8.6); verify WebSearch through the broker in A4 | A4 |
| A uid with no passwd entry, and git with a repo-local identity | Fine as is | — |

### 8.3 Schedules and Scout's `runtime: remote` slot

Scout's schedule slots already carry `runtime: local | remote`; the dispatcher rejects `remote` today. In this design:

- **The person's Scout owns the slot definitions** (Scout's Plan 7 recommendation).
- **Agnes owns the firing.** An Agnes schedule fires a `remote` slot, so it runs with the laptop closed.
- **A schedule stays the owner's alone,** created in an interactive session, as the Agent Schedule term says. Scout cannot create one headless. Scout *proposes*:
  - At link time the remote slots ride the link proposal (§8.1). Later, `scoutctl schedule push-remote` sends each new or changed `runtime: remote` slot as a Schedule Proposal for the person's CoS: name, cadence in local time, time zone, prompt `/scout-run <mode>`. It authenticates with the person's own user PAT.
  - Agnes extends Schedule Proposals so the owner's own PAT may file them for their own CoS. Today proposals come only from a live web chat.
  - The command prints the confirmation link. The schedule exists only after the owner presses Create schedule in their browser. A proposal expires after a day, as today.
- **Lease flag.** A schedule created from a Scout proposal has `holds_repository_lease = true` (§5).
- **Editing a slot** files a new proposal; the old schedule stays until the owner confirms the replacement. Changing a slot back to `local` files a removal proposal. Until the owner confirms it, the lease makes sure the two places never write at once.
- **No double brief.** When the person has a linked Scout, the CoS's own 08:00 brief (CS1) is not created, or is removed, wherever the briefing slot runs, laptop or Agnes. The Scout briefing *is* the CoS brief. This extends CS1's rule for an existing executive-assistant agent.

### 8.4 The git broker against the Agnes-hosted remote

The broker today dials only `github.com`, attaching the agent's own `git/<host>` credential. Its rule is that every `GIT_HOSTS` key is an upstream dialed with a secret, also listed in `GIT_CREDENTIAL_HOSTS`. The repository is neither, so it gets **its own sandbox route**, not a `GIT_HOSTS` entry: `/api/broker/knowledge-repository/{info/refs|git-upload-pack|git-receive-pack}`, reached through the relay like the git broker. The exact prefix is the builder's call.

- **In-process.** It is served by the same `git http-backend` plumbing as §3, with no outbound HTTP and no credential.
- **Identity.** The ticket's session must be a session of an agent owned by the session's user. It resolves that user's repository only. The read claims the session private exactly like §6; a session that cannot be private is refused `403 session_not_private`.
- **Push** additionally requires a lease held for this run or session (§5). The broker attaches the lease server-side.
- **Not configurable.** `GIT_HOSTS` is unchanged, and the new route is a code path, not a host entry.

### 8.5 Run length

The job timeout is 30 minutes today. Scout medians fit (15–21 min). The p90s (26–45 min) and maxima (69 min dreaming, 193 min briefing, 325 min research) do not.

- **Execution profile field `max_run_minutes`,** under a new ceiling `agents.execution.max_run_minutes_ceiling` in `instance.yaml` (default 30, so nothing changes until an operator raises it).
- **The job's timeout** is the profile value when set, clamped to the ceiling. Otherwise it is today's default, with its existing source (`AGNES_AGENT_RESPONSE_JOB_TIMEOUT_S` in `app/worker/kinds.py`). `max_run_minutes` is a per-agent value, not a second source for the instance default, and no new environment variable is added. `max_run_minutes` joins the profile's fields (`PROFILE_FIELDS`).
- **The lease** is renewed on the run's heartbeat, so a long run keeps it, and a killed run loses it at the TTL.
- **Recommended for Scout:** a ceiling of 60 minutes and `agent_job_durable_runs` on, so a deploy does not silently kill a run.
- **Scout-side:** split the long modes into schedule rows of at most one phase each. Dreaming's feedback, KB deep work and wishlist become separate rows; research takes one target per run. Each row then fits 60 minutes (R3).
- **A run that hits the limit** ends with its End Reason. Its pushed phases stay, and the next run continues from the repository.
- **Per-turn idle limit.** A long Bash step that prints nothing can hit the per-turn idle limit (300 s) before the run limit. A4 checks the `scout` template against it, and Scout's long engine steps print progress.

### 8.6 Egress

| Scout need | Under `docker_egress_mode: none` (the default) |
|---|---|
| Model calls | Broker, no egress |
| Connections (Slack, mail, calendar, Drive, Linear, GitHub) | Passthrough tools through the `agnes` MCP server, no egress |
| The repository | The sandbox repository route (§8.4), no egress |
| `WebSearch` | A server-side tool the model provider runs, so in principle it rides the brokered Messages call. **Unverified**: the spike's run used `open` egress, the only setting where its venv could build, and no WebSearch call survived in its transcript. Whether the broker forwards and bills server-tool requests is one cheap test in A4. Until it passes, "research works under `none`" is an open question |
| `WebFetch`, `gh`, `pip`, self-update, Telegram | Not available. `gh` → GitHub connection tools; self-update → off in hosted mode (the version is the marketplace's); Telegram → Agnes notifications; `WebFetch` → only where the operator sets `allowlist` or `open` |

**Research quality depends on egress.** Per-agent egress on the docker provider does not exist. It is a follow-up, recorded in the PR body rather than built here. This design adds **no new outbound destination from the Agnes server**: the repository is local, and the Scout marketplace is an admin-registered marketplace, a destination `docs/on-prem-deployment.md` already lists.

### 8.7 Budget and model (ruling 4)

- **Budget.** Every model call goes through the broker and is charged to the CoS:
  - `token_budget_monthly` refuses with `429 budget_exhausted`;
  - `run_budget_usd` refuses with `429 run_budget_exhausted`;
  - the priced `llm_calls` ledger records every call.
- **Scout's own gate.** Scout's daily budget gate, in hosted mode, reads Agnes spend (`agent_usage`) instead of its local ledger (R3).
- **Model.** A slot's `model:` must be the CoS's pinned model or on its utility allowlist; otherwise `403 model_not_allowed`. The admin chooses the CoS model for the rollout group.
- **No personal login.** No claude.ai token or `CLAUDE_CODE_OAUTH_TOKEN` is stored in Agnes or used by a hosted run.

### 8.8 Laptop and Agnes together, for one person

**Slot ownership decides where a mode runs.** Each slot in the person's Scout schedule is `runtime: local` or `runtime: remote`. A local slot fires from the laptop's dispatcher; a remote slot fires from its Agnes schedule (§8.3). One slot never fires in both places. The lease (§5) is the safety net when two runs of different slots, or a run and an interactive write, overlap. The second one skips, records the skip, and Scout's `on_miss` decides whether it fires later.

**The 08:00 brief.** The briefing slot's owner sends it:
- **Remote.** The Agnes run posts into the CoS conversation.
- **Local.** The laptop run posts its wrap-up into the same CoS conversation through the agent-posts API, with the person's own PAT for their own CoS. Slice A5 opens that path if a user PAT cannot post today. It replaces Scout's Slack DM wrap-up when the vault is linked.
- **Neither.** The CoS's own CS1 brief does not exist while a Scout is linked (§8.3). If a local briefing does not run because the laptop is asleep, there is no brief until Scout's `on_miss` fires it on wake. The CoS does not stand in, because a late Scout brief plus a CoS brief would be two.

**Laptop offline for days.**
- Remote slots keep running and pushing.
- Local slots do not fire.
- The laptop's lease, if it held one, expires after the TTL. Agnes runs are never blocked by a laptop that went away mid-run.
- **On return.** Before its first run, the laptop's runner fetches and replays every mirror commit (§4.1), rebases the person's unsynced hand edits, and only then acquires the lease.
- Local-Only content was not updated in the meantime, because cloud runs never see it.
- **Not in this design:** an automatic failover that moves a local slot to Agnes while the laptop is away (`runtime: failover`). It is a later Scout-side option.

**The two switches.**

| `chief_of_staff` | `knowledge_repository` / `scout_runtime` | What the person gets |
|---|---|---|
| off | `knowledge_repository` on | Repository hosting, sync and search in their own conversations with their default agent and owned agents. Scout runs only on the laptop. No CoS |
| off | `scout_runtime` on | Not possible: `scout_runtime` needs `chief_of_staff`. Saving it is refused with the missing switch named |
| on | both off | The CoS of the CoS design, with its own 08:00 brief |
| on | `knowledge_repository` on, `scout_runtime` off | The CoS plus repository search in the person's own conversations. Scout runs only on the laptop. A laptop briefing is the CoS brief (posted as above) |
| on | both on | The full design: Scout Runs on the CoS in Agnes, slots split between laptop and Agnes as the person chooses |

**A person who has no Scout** never sees any of this. A person whose Scout is not linked keeps today's laptop Scout and, where `chief_of_staff` is on, a CoS that knows nothing of it, so they get two morning briefs. Agnes cannot see an unlinked vault. Scout offers linking when it finds an Agnes login on the laptop (R1). Linking the vault (`scoutctl repo link`) is what makes Scout the CoS's engine.

## 9. Connector mapping

Scout's phases name tools by short name, for example `slack_search_public_and_private`. The only hard namespace in its phases is `mcp__fathom__`. Its health telemetry keys on `mcp:claude_ai_*`. In Agnes the same work tools are MCP Sources the person connects under My connections. The model sees them as passthrough tools of the `agnes` MCP server, named `<source name>.<exposed_name>` (`app/api/mcp_passthrough.py`). They exist only for admin-registered MCP Sources the person has connected; on an instance with none, every connector phase degrades. The spike saw exactly that.

**Agnes side (slice A5):**

- The agent tool listing (`agent_tools`, `GET /api/v1/agents/{id}/tools`) returns, per passthrough tool, its MCP Source's **catalog id** (`slack`, `gmail`, `google-calendar`, `google-drive`, `linear`, `github`), its **upstream tool name** and its exposed name. A field that is missing today is added.
- Exposed names of catalog sources stay stable across releases.

**Scout side (slice R3):** a mapping file `connectors.agnes.yaml` in the plugin, per Scout connector:

| Scout connector | Agnes catalog id | Notes |
|---|---|---|
| `slack` | `slack` | Map each short name to the catalog server's upstream name; same names expected, verify |
| `email` (Gmail) | `gmail` | claude.ai's Gmail tool names differ from the catalog server's; map each |
| `calendar` | `google-calendar` | Map; `/scout-plan` writes events, so it needs a mutating grant |
| `drive` | `google-drive` | Map |
| `linear` | `linear` | Map; the one tool Scout writes back to |
| `github` (`gh` CLI) | `github` | Hosted phases use GitHub connection tools instead of `gh` |
| `granola`, `fathom` | none in the catalog | Absent in hosted runs unless an admin registers an MCP Source; phases with `requires: granola` drop out |
| `claude_sessions` (cc-sessions cache) | none | Laptop-only; a later source could be the person's own Agnes session telemetry |

Hosted detection reads the tool listing instead of `claude mcp list`. Hosted brain assembly selects phases by the connectors present. Health telemetry keys on the catalog id.

## 10. Scout modes and the Chief of Staff pieces

| Scout mode | CoS piece | In this design |
|---|---|---|
| **Morning briefing** | CS1, the 08:00 brief | The Scout briefing is the CoS brief; no second brief (§8.3). Delivered into the owner's CoS conversation with `post_to_conversation`, plus the autonomous-agent Slack ping |
| **Consolidation** | CS5, wider watching | Scheduled consolidation is the polling form of CS5. When CS5's event wakes exist, an event may start a consolidation instead of waiting for the next slot (later, not in this design) |
| **Dreaming** | none | Scout's own self-improvement over the repository. Feedback comes from reactions on its CoS conversation messages in place of Slack DM reactions (R3). It never writes CoS memory directly; distilled facts go through §12 |
| **Research** | CS6, helpers | A research run is the natural CS6 helper: web egress and no personal connections. Until CS6 exists, it runs as a schedule row on the CoS |
| **Work** (`/scout-work`) | the owner's live conversation with their CoS | The person's own Private Session: repository search, approvals on mutating tools, the lease taken on the first write |
| — | CS2, CS3: CoS-to-CoS threads | Repository content excluded (§11) |
| "Your input needed" digest items | CS4, decision briefs | A Scout item that needs the owner's decision may later be filed as a brief (not in this design) |
| — | CS7, `decide()` | Denies repository-derived content (§11) |

## 11. Disclosure: CS7 and the read boundary

**This diverges from the CoS design's "open first" decision.** The CoS design allows every disclosure today and adds rules later. For Personal Knowledge Repository content and anything derived from it, ruling 3 makes the default **deny**. It stays deny until per-note privacy and a read-boundary design both exist; this design adds neither.

The rule is enforced in two layers, so neither has to be perfect.

**1. Structural: a CoS seat cannot read the repository.** A `cos` seat turn (CS2/CS3) runs as its owner in a Channel Thread that both owners read. Condition 7 (§6) keeps its origin from ever becoming a Private Session, even though the task session that runs the answer has one starter and no other participant. So `RepositoryReader.session` refuses it, and the repository tools are not advertised there. The same holds for every place repository-derived content could ride into such a run:

- **Memory.** A cos-seat session is delivered as "on someone else's behalf" (unified memory §8.1): organisation scopes plus `agent:<A>`, never `user:<owner>` and never `agent:<A>/user:<owner>`.
- **Agent scope.** A Memory Note whose provenance is the repository (§12) can never be rescoped to `agent:<A>`, which every caller receives. The rescope is refused `422 repository_derived_note`. M13 promotion is the only way out, and that is a different text, reviewed.
- **Transcripts.** A cos-seat task run receives no transcript, topic history or run output from a Private Session of its owner. Task context is built from the thread and the task alone.

**2. The choke point: CS7 `decide()` denies.** Every session gets a mark, `knowledge_repository_touched_at`. It is set when the session reads the repository, receives a repository-derived Memory Note, or receives output from a session that has the mark. `decide(asker_user_id, asker_agent_id, owner_user_id, topic, verb)` returns `deny` with reason `personal_knowledge_repository` when the answering session has the mark. Layer 1 should make that impossible, and layer 2 makes it auditable when it is not. Every decision row records the reason. Changing this later is one rule in `decide()`, as Matyáš asked.

**What Alice's CoS can still do for Bob.** Bob's CoS asks Alice's CoS: "Did Alice agree the 8% vendor discount?" Alice's cos-seat run cannot read her repository and receives nothing derived from it. So it answers only from what the CoS design already gives it:

- her calendar, mail, Slack and Linear, through her connections in `owner` mode;
- the company data and organisation memory she may read.

Then one of three things happens:

1. **A source has it.** A Slack thread in which Alice wrote "ok with 8%". Alice's CoS answers, citing the thread.
2. **No source has it.** Alice's CoS says it does not know.
3. **It is Alice's to decide.** Alice's CoS sends her a CS4 decision brief. The brief goes to Alice's own conversation, a Private Session, so it may show her what her repository says ("your note of 14 Oct says you agreed 8% on the call") next to the proposal. Alice's answer then goes back to Bob's CoS. **Her answer is the consent step:** the words that reach Bob's side are the ones she approved or wrote, never the note itself.

The brief's repository excerpt is built in a separate private run of Alice's CoS, never in the cos-seat run. The cos-seat run receives only Alice's answer: Approve on a proposal the cos-seat run wrote itself, or the text Alice typed. That answer is a person's own words, not output of the marked session, so it carries no mark, and `decide()` allows it. A6 builds this split.

**What lifts the deny, later and not here.** All three are needed:

1. **Per-note privacy: Scout #453.** Notes marked `visibility: private` reach only owner-only surfaces, never a shared one or any disclosure (Scout card SC2, the [merged spec](https://github.com/Raven-Scout/Scout/blob/d1325317/docs/superpowers/specs/2026-10-20-per-note-privacy-design.md)).
2. **Per-note sharing: `federation_scope:`.** The person declares note by note who may learn from a note: `none` by default, then named people or groups, or `org`. The index stores the field (§7).
3. **A read-boundary design that meets the six host conditions in #486 §12.** Agnes must provide all six:
   1. no vault checkout or raw index in a peer-facing turn;
   2. a principal the host fixes, not the model;
   3. an answer-time recheck of every cited path's label;
   4. audit the owner can review;
   5. revocation on the next read;
   6. the owner's own opt-in.

   Layer 1 above is already condition 1.

   On top of the six, the read boundary itself: a CoS answer built from repository content must land somewhere the other owner can read, without exposing the rest of the answering session. For example, a disclosed excerpt is a separate, audited object, not a transcript, and the cos-seat run that publishes it never had the repository in its context.

When that read path is built, it resolves every `group:` principal against the owner's *current* memberships at read time. A group the owner has since left admits nobody, so a stale membership cannot keep sharing; this is agreed with #486 §12. The same holds for a removed or deactivated `person:` and for `org` after the owner leaves the instance.

The CoS `decide()` rules table then gains an `answer from repository: federation_scope ⊇ asker` rule, and the mark becomes "touched only notes whose `federation_scope` admits the asker".

## 12. Distilled facts as personal memory

Reviewed with the brain coordinator on 20 Oct.

**Shape.** One source kind on the one capture dispatcher (M12 PR 4, #5040, `feat/memory-capture-dispatcher`): **`personal_repo`**, the identifier #5040 uses, routed to `personal_note` only (`PERSONAL_ONLY_SOURCES`).

**Trigger.** The index job (§7), when `knowledge_repository_capture` is on and the person's `user_memory_settings.mode` is not `off`.

**Input.**
- `RepositoryReader.capture(user_id)` over the files changed between the last captured SHA and HEAD.
- Only entity, topic, project and source notes.
- **Private notes included**, into the owner's personal scope only (#486 §7.3).
- **Daily action-item files excluded.** They are transient and re-tiered every day, so a statement from them goes stale at once (my call).
- Local-Only Paths are absent by construction.

**How much.**
- **Incremental capture** has a cap per index run, `knowledge_repository.capture_max_per_run` (default 5).
- **The first import** is a separate **backfill** the person starts: `POST /api/me/knowledge-repository/capture/backfill`, `agnes knowledge-repo capture backfill`. It runs in chunks through the same checks and shows a visible progress count. A daily cap over about 950 notes would take months.

**Candidates.**
- **What a statement is.** One standalone statement about the person's own work, written in the house style of `remember`.
- **Provenance:** `{source: personal_repo, path, commit_sha, visibility_at_capture}`.
- **Private-sourced items are pinned to the owner.** An item whose source was private at capture time, or is private now, is never promoted out of the personal scope: not by M13, not by any later path. It is never used to answer another person's agent. Promotion refuses it with `422 private_source_note`.
- **Destination: always `user:<owner>`.** The routing table sends this source kind to `personal_note` only. It never routes to `organisation`, `agent_lesson` or `open_question`.
- **Fate: the person's own setting** (Jordan's U5 ruling, 15 Oct). It is one Ask/Auto setting, default Auto.
  - Each candidate alone gets a model check. It is pending on any failure, and active otherwise, with "Remembered: X" and Undo/Edit.
  - A wrong note only ever reaches its owner, so this is the case U5 already decided.
- **Third parties.** The model check refuses a candidate whose subject is another person rather than the owner. Many Scout pages are machine-written from mail and Slack and are about colleagues. "Jana is on leave in November" is about Jana; "I cover Jana's accounts in November" is about the owner.

**Withdrawal.** The index finds these by diffing SC2's per-file labels between commits (§7).

**Re-validation on every change of a cited path.** Whenever a HEAD change touches a path that a repository-derived note cites (an edit included, not only a deletion), the index re-validates the note against the path's new text with the same model check:
- if the new text still supports the statement, the note's provenance moves to the new commit;
- if not, because the statement was removed or corrected, the note is retired, and a corrected statement may be captured afresh.

The note is also retired, without a model call, when a later change:
- deletes the cited path;
- moves it under a Local-Only Path;
- or leaves its `commit_sha` unreachable from HEAD (after an erase and re-link), and the path at HEAD fails the re-validation above.

This mirrors how Approved Upstream evidence is withdrawn when the upstream note is deleted.

**A note that turns private** keeps its personal item: the label diff only sets the item's private flag, which pins it to the owner as above. If a label change, a promotion or a later Stage 2 federation path would show such an item to anyone but the owner, it is retired from *that path*. The owner's personal copy stays (#486 §7.3).

**Delivery** (the M12 follow-up, built in slice A7, not in M12 itself):

- **Who receives it.** A repository-derived note follows the raw-access rule, not the general personal-note rule. It reaches only Private Sessions of the person, on their default agent and the agents they own. That holds even if cross-owner delivery of personal notes returns after the read-boundary design.
- **The hook.** All of this lands in M12's one selection, `app/chat/session_memory.py::select_session_memory(session, owner)`. Every delivery path goes through it: the engine tarball, the docker workdir, the per-turn delivery records, the scoped-agent override and the bench reader. Personal notes are built in `_personal_notes(person_id, as_of)`, behind the private-conversation gate `personal_notes_agent`, and the eligibility rule goes there.
- **The private claim.** When an eligible repository-derived note would be included, the selection **claims the session private before rendering**, in the same `UPDATE … RETURNING` as §6. That also makes `mark_shared` refuse invites, and keeps export, session analysis and capture away, which is the §11 boundary. A session that cannot be claimed gets no repository-derived note.
- **Sub-share.** Repository-derived notes get their own sub-share of the personal share: one more key in `allocate`'s ranked map, plus a share in `RulesBudget`. That keeps hundreds of auto notes from crowding out what the person typed.
- **Sweep.** The memory isolation sweep gains one case: a repository-derived note never reaches an `agent:<A>` reader or a non-private session.

**Scope moves.** A repository-derived note is never rescoped to `agent:<A>`. The refusal lives at the single scope-move entry point (M13's, once it exists) and in `write_memory`, never in callers.

**Promotion to company knowledge** only through M13: the person's deliberate move, a generalised text stripped of people, through review. Never a scope change of the note, and never automatic.

**What is built where.**
- **The dispatcher card** leaves the seam: the source kind and the routing row.
- **Slice A7** builds the reader, the extraction, the backfill, the withdrawal and the delivery rule.

## 13. Configuration, switches and parity

**Switches** (`app/switches.py`, default off, rows at the end of the block, the rollout-switch lifecycle):

| Switch | Gates | Needs |
|---|---|---|
| `knowledge_repository` | §3–§7: hosting, sync, lease, index, search tools, the private-session guarantees | Postgres |
| `scout_runtime` | §8–§9: hosted Scout Runs, proposals from a PAT, the broker target, `holds_repository_lease` | `knowledge_repository`, `chief_of_staff`, `chat.provider: docker` |
| `knowledge_repository_capture` | §12 | `knowledge_repository`, `chat_user_memory`, M12 |

The §11 rules need no switch of their own: they are on whenever `knowledge_repository` and `chief_of_staff` are both on, and cannot be turned off separately.

**`instance.yaml` keys,** read on every call, declared in `_KNOWN_FIELDS`. The `knowledge_repository` section is added to `_STATIC_EDITABLE_SECTIONS` and classified in `_SECTION_BASELINE_EFFECT`.

| Key | Default |
|---|---|
| `knowledge_repository.include_groups` | `[]` (nobody until set) |
| `knowledge_repository.max_repository_mb` | 500 |
| `knowledge_repository.max_blob_mb` | 20 |
| `knowledge_repository.lease_ttl_minutes` | 20 |
| `knowledge_repository.default_local_only_paths` | `[]`: extra seed paths on top of the built-in plumbing (§4.2) |
| `knowledge_repository.capture_max_per_run` | 5 |
| `agents.execution.max_run_minutes_ceiling` | 30 |

No secret is added: the repository needs none, and the lease token is stored hashed. No environment variable, Terraform variable or Secret Manager entry is added.

**On-prem parity.** Same code path everywhere:
- the data disk for repositories;
- Postgres for state;
- the existing chunker and embedder;
- the native runtime and a sandbox image built here.

There is no cloud-provider dependency. `docs/on-prem-deployment.md` needs no Appendix A row (no new destination). It gains an Appendix B note that hosted Scout Runs need the docker provider.

**Postgres-only.** Every new table is an Alembic revision. On the frozen DuckDB backend every route answers the typed `501 requires_postgres_backend`. Migrations are serialized with the brain coordinator's queue (one migration at a time).

## 14. C4 model impact

To be added in the slices that build them, with `python3 scripts/c4.py generate`:

- **Components (role api):**
  - `apiKnowledgeRepositoryGit`: the smart-HTTP route.
  - `apiKnowledgeRepository`: status, Local-Only Paths, lease, search, read, links, admin counts and erase.
- **Component (role worker):** `wkKnowledgeRepositoryIndex`: the index job and the capture trigger.
- **Relationships:**
  - `apiBroker` → `apiKnowledgeRepositoryGit`: the sandbox repository route, in-process.
  - `apiMcp` → `apiKnowledgeRepository`: foundation tools.
  - `wkKnowledgeRepositoryIndex` → `wkMemoryCapture`: the capture source kind.
  - `apiAgentSchedules` → `apiKnowledgeRepository`: lease for `holds_repository_lease` runs.
  - `apiKnowledgeRepositoryGit` → `stateDisk`: bare repositories.
  - `apiKnowledgeRepository` → `appState`: index and lease tables.
- **Workstation:** a new component `scoutEngine` (the person's Scout engine and vault), with:
  - → `apiKnowledgeRepositoryGit`: sync;
  - → `apiKnowledgeRepository`: lease;
  - → `apiAgentSchedules`: schedule proposals;
  - → `apiMcp`: Scout reads Agnes (P1).
- **Container `sandbox`:** the `scout` template is noted on the existing element; no new container.

## 15. Build order

Scout-repo slices of this design are `R1`–`R3`. `SC1` and `SC2` are the Scout coordinator's own card names, used here only where a row is the same work. Each slice is one PR in the repository named, behind its switch, with its own changelog fragment, user docs page changes and C4 update where it applies. Tests are the basic coverage of a new feature plus the named exceptions. The isolation sweep and the reader guard fall under *security property*; the lease fencing falls under *concurrency*. Agnes migrations go through the brain coordinator's one-at-a-time queue.

| # | Repo | Slice | Needs | Done when |
|---|---|---|---|---|
| P1 | Scout | **= Scout card SC1. Scout reads Agnes.** Agnes as a Scout custom connector over hosted MCP with a PAT (exists today, no Agnes change). Through the Scout coordinator | — | A laptop briefing cites a table or memory item it got from Agnes |
| A1 | Agnes | **Repository hosting** (§3, §4.2, §6 reader, admin counts and erase, `RBAC.md` exemption, `agnes groups list --json` over the share targets if missing (§7), isolation sweep for the git route, user docs page `app/user_docs/` "Your Personal Knowledge Repository") | — | A person creates and pushes a repository. A second person, an admin, a paused admin, an agent PAT and view-as all get `404` on fetch. A push touching a plumbing path from §4.2 (for example `.scout-cache/`), or a path the person added such as a trading folder, is refused `local_only_path_pushed`, while a push of `knowledge-base/personal/` is accepted. `GET /api/admin/knowledge-repositories` shows counts and no paths |
| R1 | Scout | **`scoutctl repo link | sync | unlink`**: filtered mirror, commit map, replay, snapshot first commit, Local-Only list from Agnes, the sync command taking and releasing the lease once A2 exists (§5), OTLP content off for the vault | A1; #453 build plan Task 11 (writes `.scout-state/privacy-policy.json` and the label manifest on each sync, refuses Local-Only paths) | A laptop vault links and syncs. A commit made directly on the mirror replays onto the laptop as one commit. A Local-Only file never appears in the mirror's history |
| A2 | Agnes | **Repository Writer Lease** (§5): table, REST, CLI, MCP, push fencing, enforced per repository from its first lease (§5 → *Rollout*), owner force-release | A1 | On a repository that has had a lease, a push without one is refused `repository_lease_not_held`; on one that never had a lease, a lease-free push still succeeds. Laptop holds the lease; a second acquire gets `409 repository_lease_held`. A push with an old generation is refused. An expired lease is taken over |
| R2 | Scout | Lease in the runners: acquire, renew, release, `lease_held` / `lease_unavailable` skips | A2, R1 | A laptop run while Agnes holds the lease is skipped and recorded |
| A3 | Agnes | **Index and search** (§7, §6 session reader and private claim, conditions 2 and 7 for repository reads, OTLP content off, admin-transcript sweep, `Private Session` honoured on every admin transcript route) | A1 | The owner's conversation with their own agent finds a note by content and by backlink, and the session is private. The same tool in a session on someone else's agent, or in a session whose origin is `cos_thread`, is refused `session_not_private`. An admin search returns nothing. `knowledge_search` is unchanged |
| S2 | throwaway | **Spike** (done, both stages, §8.2): one real Scout mode in a native sandbox; measures time, tools, connector gaps, git | — | Findings note in the shared notes folder; §8.2 updated if needed |
| A4 | Agnes | **Runtime seams** (§8.2, §8.4, §8.5): the sandbox repository route, server-held lease for runs, `max_run_minutes` with its ceiling, `scout` sandbox template, marketplace same-repo `git-subdir` resolution at the entry's `ref` (§8.2), the runner-crash diagnosis and the no-replay rule for Scout Runs, a WebSearch check through the broker | A2, A3, S2 | A CoS sandbox clones and pushes its owner's repository with no credential in the sandbox. A run of 45 minutes completes under a 60-minute ceiling. A crashed Scout Run ends without replay and releases its lease. A run on someone else's agent cannot clone |
| A5 | Agnes | **Linking and schedules from Scout** (§8.1, §8.3, §9): the link proposal (CoS settings plus remote slots, confirmed once in the browser), Schedule Proposals filed with the owner's PAT for their own CoS, `holds_repository_lease`, no double brief, laptop wrap-ups posted into the CoS conversation with the owner's PAT (§8.8), the switch dependency refusal, tool listing with catalog ids | A4, CS1 | `scoutctl repo link` prints a link. The owner confirms in the browser. The briefing runs in Agnes at 08:00 as the owner and posts into the CoS conversation, and the CoS sends no second brief |
| R3 | Scout | **Hosted mode**: `/scout-run <mode>`, hosted brain assembly, `connectors.agnes.yaml`, `runtime: remote` dispatch, budget gate on `agent_usage`, health merges Agnes runs, long modes split into rows, path- and env-independence (`scoutctl run prepare|finish`), engine back-ports skipped | A5 | All Scout modes complete in Agnes within 60 minutes each. `scoutctl health` shows Agnes runs next to laptop runs |
| A6 | Agnes | **Disclosure rule** (§11): condition 7 extended to passthrough reads (§6; repository reads have it from A3), the session mark, the `decide()` deny, cos-seat delivery as "on someone else's behalf", rescope refusal, cos task context without private transcripts; the brief split (excerpt built in a private run, only the owner's answer returns); the isolation sweep extended to CoS seats | CS2, CS3, CS4, CS7, A3 | Bob's CoS asks Alice's CoS something that only Alice's repository answers. Alice's CoS answers from her other sources, says it does not know, or briefs Alice. Bob's side receives only Alice's own answer. The decision row shows `deny / personal_knowledge_repository` whenever the mark is present |
| A7 | Agnes | **Capture source and delivery** (§12): `RepositoryReader.capture`, extraction with the third-party refusal, backfill, withdrawal, the eligibility rule and private claim in `select_session_memory` / `_personal_notes`, the sub-share in `allocate` and `RulesBudget`, the rescope refusal, the sweep case | A3, M12 PR 1, M12 PR 4 | A pushed topic note yields at most five personal notes in that run, each citing path and commit, active or pending by the person's setting. Deleting the note retires them. A non-private session and an `agent:<A>` reader never receive one. None ever reaches an organisation proposal |
| #453 | Scout | **= Scout card SC2 (#453):** `visibility: private` and `federation_scope:`, through the Scout coordinator | — | Scout's shared surfaces never carry private notes. The index stores the label |

P1, A1 and S2 can start at once. A6 waits for the CoS pieces on `hack/workforce` to land on `main`.

## 16. Calls made in this design

These are the builder's calls, recorded so a reader can change them:

1. **Term.** "Personal Knowledge Repository" in Agnes; Scout keeps "vault".
2. **Reader.** The Private Session rule is the read boundary for raw access, extended with content-export and admin-transcript guarantees. No new session kind.
3. **Index.** A separate store under its own reader, not a Collection.
4. **Search.** The repository is searched by its own tools, not by `knowledge_search`.
5. **Sync.** The hosted repository is a filtered mirror whose history starts at link time; earlier history stays local.
6. **Lease.** Held in Agnes, renewed by the server for Agnes runs. A linked laptop skips runs when Agnes cannot be reached.
7. **Schedules.** Scout files Schedule Proposals; it never creates schedules headless.
8. **Run length.** A per-agent `max_run_minutes` under an `instance.yaml` ceiling, plus Scout splitting long modes.
9. **Capture.** Repository-derived notes follow the person's memory setting (U5), are capped per index run with a separate person-started backfill, refuse third-party subjects, and are delivered only to Private Sessions on the person's own agents. Revised after the brain coordinator's review.
10. **Image.** The `scout` sandbox image carries dependencies only, never Scout code.
11. **Admin transcripts.** Only repository-marked sessions are withheld from admin transcript surfaces, not every private session.
12. **Linking.** A link proposal confirmed in the browser carries the CoS settings, because the execution-profile route keeps requiring a browser session.
13. **Condition 7.** Agent-to-agent origins can never make a session private. The change is in `session_audience.py`, and CS2 names its origins in the refused list.
14. **Default Local-Only list.** Machine plumbing only, per D6. Scout's link step adds trading paths where a vault has them.
15. **Capture skips daily files.** They are transient, even though D5 now admits private notes to capture.

## 17. Open questions

1. **The pilot instance.** Which instance pilots this, and does it run `chat.provider: docker` on Postgres? A4, A5 and R3 cannot be checked anywhere until one does.
2. **CS1 landing.** A5 and A6 assume CS1–CS4 and CS7 land on `main` roughly as specified. If CS1 changes shape (an `agents.role` marker against the binding), A5 hosts Scout Runs on whatever CS1 marks as the CoS. If CS1 does not land, A1–A4 still ship and Scout runs only on the laptop.
3. **Condition 7 coordination.** A3 owns condition 7 for repository reads, and A6 extends it to passthrough reads. Both change `session_audience.py`, which CS2 also touches. Matyáš needs to agree that CS2 adds `cos_thread` and `cos_helper` to the refused origins, and never to the repository's origin list, whether CS2 lands before or after A3.

4. **Principals a person can type.** Nobody writing frontmatter in Obsidian will type a 32-hex group id. Two options:
   - **Likely resolution:** the note carries a human handle, a group's name or an email. Scout's link and sync step resolves it against Agnes (`GET /api/sharing/groups`) into the effective policy in `.scout-state/privacy-policy.json`, as ids, and fails closed: a handle it cannot resolve admits nobody. The id stays the access key; the handle is only what the person types.
   - **The alternative:** Agnes gains a stable group handle, separate from the display name, that frontmatter may name directly.

   Jordan settles this in review. It is latent until the deny lifts (§7).

## 18. Not in scope

- Rules that let repository content reach another person's agent (§11 lists what must exist first).
- Per-agent egress on the docker provider.
- Event-driven consolidation (CS5 wakes).
- Scout content as Knowledge Graph claims.
- Mobile or Obsidian-style reading of the repository in Agnes's own UI. The person reads it on their laptop; Agnes offers search and read.
- Moving the laptop's Scout off `claude -p` (Scout #284).
