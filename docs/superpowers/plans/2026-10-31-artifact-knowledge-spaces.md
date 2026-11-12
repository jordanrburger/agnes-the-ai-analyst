# Artifact knowledge spaces: pages, agent contributions and collections

Status: product direction approved; initial implementation exists on the branch and is under review. The slices below include deferred work and are not a delivery checklist marked complete. No deployment or human acceptance is claimed. Owner: product owner. Implementation branch: `codex/artifact-knowledge-spaces`. Evidence inspected at checkout `0baa18dff5`; verify current main and overlapping PRs before each build wave.

## Current implementation boundary

Implemented in the initial branch: flat Markdown subpages with stable IDs, independent version histories, stale-base checks, trash/restore, portable blob cleanup, REST/CLI/MCP operations, a budgeted page map in knowledge context, explicit agent content grants, and Artifact Collection marker/membership with independently filtered member reads. The existing artifact body remains logical page `home`.

The web contribution is a direct Markdown create/edit dialog and page preview/history in the main-origin Artifact detail page (`PagesSection.tsx`). It publishes directly with a base version. It is not the existing rich editor made page-aware: durable working copies, autosave, assistant conversations per page, rebase/carry-changes-over integration and retry recovery through working copies are deferred. Current unsaved dialog edits stay in browser memory, with a leave/discard guard. Reader-host page navigation and stable public page URLs are also deferred; the public share link still opens the homepage. Full-text indexing/search across subpages and cross-artifact embeds are not part of this slice.

Before the user stopped local execution, four focused PG page/grant tests and five knowledge-budget tests passed. These establish service-level behavior, not the entire runtime credential chain or browser acceptance. Live REST checks covered page revisions, stale-base conflict, history, trash/restore and collection membership. The live agent probe created a real agent and durable PAT, then correctly received 401 on `/api/artifacts`: that credential is not an artifact runner credential. Agent-session publication, browser acceptance, full gates and remote verification remain separate pending evidence. No further local tests or app runs are permitted for this task; remaining execution belongs on the authorized remote runner.

## Product contract

An Artifact is one knowledge space. Its homepage, pages, decisions, journal and attachments share the Artifact's access boundary. Roles still distinguish reading from editing. A saved query result is published content for which its author and delegated agent are responsible. Per-reader live queries are a separate capability.

An Artifact Collection has a homepage and links to independently permissioned Artifacts. One Artifact can belong to several Artifact Collections. Membership never grants source access. Later live embeds retain source permissions; copied text and authored summaries follow destination permissions. The first collection implementation needs links, not embeds.

Use the qualified term **Artifact Collection**: `GLOSSARY.md` already reserves **Collection** for Library documents. Add Artifact Page and Artifact Collection glossary definitions in the implementing PRs, not as changes to the existing Library concept.

Reuse rollout switch `artifact_knowledge_spaces` on all new surfaces. The editor additionally requires `artifact_web_editor`. Existing homepage behavior remains available if the rollout switch is turned off. New page, collection and content-grant surfaces, including their reads, are gated; stored subpage data is retained but these surfaces become unavailable. A separate read-only fallback is deferred.

## Architecture decision

Use explicit page metadata and page-version tables, not hidden child Artifacts. A child Artifact could accidentally appear in discovery, acquire an independent share link or grant, or diverge from its parent permissions. Do not broaden the primary key of the existing `artifact_versions` table: its version identity is already referenced by comments, publishing receipts and consumers.

The homepage keeps its existing storage and publishing path. The page resolver exposes stable logical ID `home` scoped to the Artifact. It has no metadata backfill or duplicate page-version rows. Old URLs and commands remain homepage aliases. Working-copy integration resolves this logical ID separately from subpage IDs.

Subpages use `artifact_pages` and `artifact_page_versions`, reached through a new PG-only repository factory. A page is always resolved together with its parent Artifact; an arbitrary page ID cannot escape the requested parent. Page IDs survive title changes. First release: ordered flat Markdown pages. Nested navigation, page-specific sharing, live queries on subpages and arbitrary HTML subpages are deferred.

### Publishing target abstraction

Keep `ArtifactsService._write_version` as the sole entry point for version publication. Its optional page target dispatches to the Markdown page publisher; the existing homepage transaction and side effects remain intact. Extract only common blob upload into a shared helper. Page publishing has its own short reservation/finalization path with parent-wide quotas, page-specific base checks, actor attribution and durable abort cleanup. Do not copy the whole homepage publisher or introduce a generic framework for live queries, covers and approval side effects that subpages do not support.

Common guarantees:

- Reserve under the relevant target row lock and compare against the latest live or reserved version, not a pinned displayed head.
- Upload immutable HTML and retained Markdown through the existing portable object store.
- Finalize and move the target head transactionally; out-of-order upload completion cannot move the head backwards.
- Preserve actual human and agent attribution. Do not copy security-review state from another version.
- Reuse document building, size checks and design/content-system resolution. Subpage publishing rejects live queries and actions in the first slice; it must not inherit the homepage query bundle accidentally.
- Page keys include parent and page identity: `artifacts/{artifact_id}/pages/{page_id}/v{number}/...`. Homepage keys stay unchanged.
- Apply parent-wide daily quota and storage accounting while stale-base conflicts are page-specific. Brief parent counter locking is acceptable; changing a sibling page must not invalidate the caller's base version.
- Extend the existing reservation sweeper, deletion outbox and referenced-object accounting to page objects. Never ship objects that cleanup treats as orphans.
- Homepage-only side effects stay with that target. Page publication triggers parent discovery refresh and page-aware history/notification data without pretending its version number is a homepage version.

The initial refactor must preserve current homepage outcomes before adding the page target.

## Data migration

One serialized Alembic revision per integrated wave, numbered against the then-current main. No DuckDB migration. New repositories use factories and a typed unsupported-backend response.

Suggested fields:

- `artifact_pages`: stable ID, parent Artifact FK, title, position, head/latest counters for subpages, created/updated timestamps and trashed timestamp. The logical homepage is controlled by the ordinary Artifact lifecycle.
- `artifact_page_versions`: page ID + version number primary key, reservation/live state, publishing actor IDs, title/note/base version, retained-source and HTML keys/hash/sizes, pinned system refs/digests, publish token, reservation/finalization timestamps. Match shared publisher requirements rather than copying unrelated live-data fields.
- Working copies: add page identity, retain nullable page identity as the legacy-home representation during migration, and enforce one copy per parent+logical page+owner. Backfill explicit home identities before switching to one canonical key. Existing unsaved source and assistant conversations must survive.
- Unique publishing receipts include page identity. A token must not reconcile a different page's version.

Define downgrade behavior explicitly. Do not promise a lossless downgrade after users create pages. Verify upgrade from populated home-only data, repeatable startup behavior, constraints and supported rollback before production enablement.

## Implementation slices and dependencies

### S1 — shared publishing foundation and page data model

Owns migration, PG page repository/factory and the publisher target seam. Depends on overlap check and agreement on the target contract. Existing Artifact publishing remains the homepage path.

Likely files: `src/artifacts/service.py`, a new publisher-target module under `src/artifacts/`, new `src/repositories/artifact_pages_pg.py`, `src/repositories/__init__.py`, one Alembic revision, existing artifact publisher and PG contract tests.

Acceptance: homepage create/update/retry still works; two subpages allocate independently; same-page stale base fails; upload failure never exposes a partial version; cleanup retains live page objects and removes failed reservations. This foundation may be a separate PR, but is not called a usable feature until S2/S3 land.

### S2 — pages through REST, CLI, MCP and knowledge bundle

Depends on S1. Add list/create/read/publish/trash/restore with typed models and parent-level authorization. Prefer a dedicated `app/api/artifact_pages.py` and CLI module rather than enlarging the existing monolith. Expose first-class foundation tools using the existing transport registry. Commands and tools return parent ID, stable page ID and page version.

Suggested route family: `/api/artifacts/{artifact_id}/pages`, with `/{page_id}`, `/content`, `/versions`, and lifecycle operations. Final method names follow the command-UX and API conventions. Homepage operations resolve to existing semantics; page creation accepts Markdown and a title. A page read has paging and immutable-version provenance compatible with `artifact_read`.

Extend `app/artifacts/knowledge.py` with a budgeted page map and explicit omitted-page read instructions. Do not concatenate every page into the context. Page indexing and search results carry page identity and parent permission checks; if full-text page indexing is deferred, state this limitation visibly in the API/docs rather than returning misleading whole-space search claims.

Update REST docs, CLI help, MCP registry/approval classification, route audit posture, generated OpenAPI/TypeScript schemas, user docs and glossary in this slice. New endpoints must satisfy triple-surface checks.

### S3 — reader navigation and page-aware editor (deferred beyond the direct detail dialog)

Depends on S1/S2 and coordination with viewer PR #5319. Add parent-scoped page navigation and stable page URLs. Reader-host content stays sandboxed. Source URLs and bookmarks survive rename. A removed page has a clear unavailable state; restoration preserves its ID/history.

Working-copy service and repository become page-aware across create, lookup, publish, retry reconciliation, rebase and deletion. Cover/title belong to the edited page; editing a subpage must not rename the parent. Assistant conversations remain per working copy, therefore per page. The initial page UI uses existing shared patterns. Editor-on/spaces-off, editor-off/spaces-on and both-off combinations are explicit acceptance cases.

Likely files: `src/artifacts/working_copies.py`, its PG repository, working-copy REST models/routes, reader routing/navigation, `web/src` artifact editor routes/hooks and page context. Inspect mirror records before touching UI.

Acceptance: create a Markdown subpage, edit with agent/CLI, open it through navigation, edit in the web editor, and inspect its own history. Two users editing different pages succeed; same-page conflict uses the existing carry-changes-over flow. Existing homepage working copies and old public links still work.

### S4 — artifact-scoped agent editing grants

Depends on usable page surfaces; coordinate with PR #5007. Existing restricted principals currently obtain read from their intersection, plus ownership of artifacts they created for the same human. Do not replace this with the human owner's full authority.

Introduce explicit content roles for an agent within an Artifact and resolve them against the live principal restrictions and continued human authority. Editing content does not automatically authorize sharing, webhook configuration, live-data settings or granting further access. Revocation takes effect on the next operation. Extend listings and all page surfaces consistently, retaining author attribution.

Ship a human-authorized grant-management surface and agent content operations. Verify an agent can edit a granted existing Artifact, cannot grant itself broader rights and loses access when revoked. Do not claim independent agent editing is delivered by S2 merely because a CLI authenticated as a person can edit.

### S5 — Artifact Collections with homepage and links

Depends on Artifact/page read contracts, not on live embeds. Separate PG collection metadata and membership from Library Collections. Store a homepage Artifact reference and ordered member Artifact references; membership is many-to-many. The homepage's permissions govern entry to this collection view; each member remains independently authorized. Management of membership requires homepage management rights, but grants on member Artifacts require the member's own sharing authority.

On invitation, show missing access only to a manager entitled to inspect the relevant members, and offer explicit existing sharing operations where authorized. A viewer sees accessible members and a generic unavailable indication where appropriate; do not expose private titles or metadata by treating collection membership as authorization.

Implement REST/CLI/MCP parity, navigation, collection context with bounded accessible members and omission information. Removing membership never deletes the member Artifact. Deleting a collection does not delete independently owned member content. Collection homepage deletion behavior must be explicit before implementation (prefer refusing deletion until collection is removed or rehomed).

### S6 — optional cross-artifact embeds

Not required for the first usable collection. Define rendering and snapshot contracts after S5 use. Live embeds check source access on every read/export/context surface. Copies and authored summaries are normal destination content. Do not weaken the author-content sandbox. External guests remain a later workstream.

## Verification and release

Use existing owning tests where possible. New tests are justified by basic coverage of new page/collection capability and the named authorization/concurrency exceptions; avoid tests that merely inspect implementation text.

Minimum behavioral checks:

1. Parent access and revocation apply to page list, content, history, source, search, reader URLs and knowledge context.
2. Independent-page publishes succeed; same-page stale/reserved conflict refuses; retry receipt resolves only its own page.
3. Failed upload/finalization and concurrent trash never expose partial content or leak untracked objects.
4. Existing homepage versions, links, working copies, pinned heads and live-data behavior remain functional.
5. Collection membership does not grant member access; copied destination content remains readable under destination rights; removing a membership preserves the Artifact.
6. Agent role changes are enforced from live authority without owner fallback.

Run `verify-agnes-change`, smoke lane and changed UI checks, then prove the journey in a disposable PG-backed app with `verify-agnes-app`. Exercise REST, CLI, MCP and browser navigation; inspect desktop, phone and dark mode for UI changes. Record exact commands/results and anything unverified. Update C4 in the same implementation PR when component relationships change, including the existing knowledge-bundle documentation debt.

Track code merged, deployment, switch enabled and human acceptance separately. Keep the product Artifact current after design changes, PRs and verification. Do not set an elapsed-time promise or claim acceptance from automated tests alone.

## Authentic agent runtime verification on the remote runner

A durable agent PAT is accepted on the agent runtime API, not directly on `/api/artifacts`. Do not add artifact routes to its allowlist: `app/auth/pat_resolver.py` documents that this token's generic user-dict branch is not an `AgentPrincipal`. There is also no `artifact` item type in `PUT /api/v1/agents/{id}/scope`. Artifacts are currently an unmodeled authority axis: `resolve_agent_authority` passes through the owner's current artifact reach, with `agent_artifact_reach` enabling the ordinary owned/shared reach calculation. The explicit content grant adds editing only within the resulting live caller/agent intersection; it does not manufacture read authority.

Public runtime journey:

1. Sign in as the human, create a restricted agent through `POST /api/v1/agents`, and mint its PAT through `POST /api/v1/agents/{id}/tokens`. Keep all four scope modes selected. Create the Artifact as a human and grant that agent content editing through the Artifact grant endpoint. Enable the existing artifact-reach switch in the disposable environment when testing ordinary owner reach.
2. Using the agent PAT, call `POST /api/v1/agents/{slug}/sessions` with `{}`. This creates a server-bound session and returns only `session_id`, not a runner bearer token.
3. Drive `POST /api/v1/sessions/{session_id}/messages` with an `input` requesting the concrete artifact tools. The actual runner obtains its scoped broker ticket internally. Native calls use `/api/broker/agnes-api` or the MCP broker; the Kai engine uses `/api/kai/mcp` with its scoped ticket. Tool-runtime sessions use `SessionTokenAuth` and the same registered narrowed MCP identity. Neither the client nor the agent PAT gets to choose a human identity in the replay.
4. The broker's `_mint_identity_jwt` or MCP token factory produces an `agent_session` token for this restricted session. `resolve_token_to_user` resolves the stored session, agent, active owner and actual caller, then calls `resolve_caller_authority` to construct `AgentPrincipal` on every request. Artifact services check that principal and the explicit content grant.
5. Record successful page and homepage edits and a separate human readback, refusals for sharing/settings/control fields/self-grants, then revoke the grant as the owner and require the next tool write to fail. Test caller/owner read loss independently. Do not report a simulated tool event from the existing scripted engine stub as an actual mutation.

A deterministic remote integration alternative can extend the existing owning `tests/test_agent_scope_e2e.py` broker-replay pattern: its `_broker_call` sends `{method, path, body}` to `/api/broker/agnes-api` with a real ticket bound to a stored restricted-agent session, crossing the real token mint/resolution and route dependency chain. Use the shared application fixture with PG artifact repositories, create a human-owned Artifact and explicit grant, then run page/home writes, control denials and revocation through that helper. Do not replace `get_current_user`, inject a prebuilt principal or call services directly in this integration case. Fixture setup may create session/ticket records as other tests in that file do; classify the result as an integration test, not a public live journey. Existing `tests/db_pg/test_artifacts_pg.py` coverage with a constructed `AgentPrincipal` remains useful service coverage but does not prove this chain. No new test or remote execution is claimed here.

## Coordination and open implementation questions

Live overlap inspection found PR #5319 (viewer), #5007 (agent sharing), #2988 (Artifact lifecycle/Library) and #5010 (guide). Coordinate ownership before editing shared files; inspect current diffs, not only titles. Other branches may move after this plan was written.

Builder-resolvable questions before S1 code: exact target interface, homepage ID backfill strategy, reuse of deletion outbox APIs and the page-event payload contract. These are technical decisions to document in the PR, not reasons to wait for the product owner. Keep migration and publisher changes coupled. Parallelize only after the interface and file ownership are stable.
