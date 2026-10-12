**Not ready to publish.** The main problems are backdated capabilities, overstated access/privacy guarantees, missing prerequisites, and significant omissions.

I reviewed all 23 major entries and additional normal entries against the sources. `origin/main` is now `7191f4b141`; compared with the declared cutoff `d3c08cbc1e`, the relevant files gained only two fragments. The findings below already apply at the declared cutoff unless stated otherwise. Nothing was changed.

Release references below refer to the [checked CHANGELOG](https://github.com/keboola/agnes-the-ai-analyst/blob/7191f4b141e5978c23f8e07143641349339b419d/CHANGELOG.md).

**1. Precision**

“Pass” means the title, summary, date and badge are supported—not independently verified in production.

| Major entry ID | Finding and correction |
|---|---|
| `2026-08-12-build-from-chat` | **Date partly wrong.** Creating/deploying from chat is supported on 12 Aug; appearing in Library arrived **14 Aug**, 0.83.17. Date that clause explicitly. |
| `2026-08-15-databricks` | **Pass.** Materialization and metrics on 15 Aug; the summary correctly dates live queries to 17 Aug. CLI/API availability supports the earlier launch. |
| `2026-08-15-table-access-policies` | **Pass.** 0.83.23 supports the scope and off-by-default badge. Some initially unsupported paths refused access rather than returning filtered data; do not expand this into “every query works.” |
| `2026-08-15-new-layout` | **Pass as a historical launch.** 0.83.25 supports the mandatory redesign and redirects. A later release restored an optional topbar. |
| `2026-08-18-choose-agent` | **Pass.** The 18 Aug Chat button and explicitly dated 20 Aug picker are supported. |
| `2026-08-18-snowflake` | **Date partly wrong.** Connection and registration shipped 18 Aug; browsing schemas/tables arrived **20 Aug**, 0.84.0. |
| `2026-08-18-schedules` | **Pass.** API/CLI schedules on 18 Aug; the summary correctly dates the builder panel to 19 Aug. |
| `2026-08-19-slack-channel` | **Access overstated.** Source says “any **gated** channel member,” not any member. Say “Channel members authorized to use Agnes can continue the thread.” Explain that this route runs under the **agent owner’s identity**. |
| `2026-08-27-chat-files` | **Several dates collapsed.** Header downloads: 27 Aug. Answer chips and default-engine support: **28 Aug**. Document/deck previews: 1 Sep. Spreadsheet previews: **2 Sep**, not 1 Sep. “Each file” also overstates supported preview formats. |
| `2026-08-27-agent-sharing` | **Access guarantee wrong.** The source establishes caller-bound **row policies**, not that the agent can access only resources the caller personally possesses. Current sharing notes explicitly describe owner access constrained by the agent’s attachments. Replace with that distinction. Per-caller usage attribution also needs Postgres. |
| `2026-08-28-fact-graph` | **Extraction launch backdated.** 28 Aug shipped ingest, search, evidence and UI surfaces. Built-in model extraction arrived **2 Sep**, 0.96.0. Keep 28 Aug as “Search document facts with their evidence”; announce automatic extraction separately. Name both graph and extraction enablement. |
| `2026-08-29-sharepoint` | **Summary overstates the initial delivery.** Folder search/deeper browsing arrived **30 Aug**. Initial ingestion needed an external producer. The 30 Aug anonymization source explicitly says Agnes records the producer’s declaration and cannot independently verify anonymization. Do not promise verified redaction before ingestion from this evidence. |
| `2026-08-30-agent-builder` | **Date and availability wrong for the full promise.** Looking through catalog/knowledge before proposing configuration arrived **23 Sep**, 1.3.0. Live Preview requires chat. Basic conversational editing can remain Available, but the card’s current combined promise needs that prerequisite or a split. |
| `2026-09-01-ai-cost` | **Backdated and too absolute.** Initial cost views: 1 Sep. Unified call ledger and broader breakdown: **16 Sep**. Owner-accessible conversation cost: **18 Sep**. Replace “Every AI call is priced” with wording acknowledging unavailable prices and partial totals. |
| `2026-09-23-metrics-for-chat-agent` | **Title overpromises behavior.** Source adds tools to retrieve definitions; it does not guarantee agents use them correctly. Use **“Agents can read your official metric definitions.”** Czech currently strengthens the unsupported guarantee further. |
| `2026-10-01-webhook-triggers` | **Summary and prerequisites incomplete.** Not every signed delivery starts a run: filters, deduplication and limits can prevent it. Say “Accepted matching deliveries start an unattended run.” Add Postgres and configured secret storage. Payload filtering is an **8 Oct** improvement, not represented by the generic “event filter” sentence. |
| `2026-10-01-artifacts` | **Pass.** 1.4.0 supports the described publishing, sharing, comments and watches; badge and Postgres requirement are correct. |
| `2026-10-01-live-data` | **Pass.** Both identities and the approved-author/version-review gate are supported by 1.4.0. |
| `2026-10-06-codex` | **Pass.** 1.5.0 supports onboarding and transcript upload. Setup instructions should retain the required restart and one-time `/hooks` review. |
| `2026-10-06-agent-wallet` | **Pass.** Experimental, opt-in, Postgres, funded wallet and test/real USDC are supported. Keep the scope to compatible paid services; this is not general online purchasing. |
| `2026-10-08-agent-voice-calls` | **Core claim/date/badge pass; prerequisites incomplete.** Owners must enable calls per agent; phone callers need verified numbers. Twilio is required for phone calls, not browser-only calls. |
| `2026-10-08-mcp-catalog` | **Missing prerequisite.** The catalog is supported, but the “enable for groups, then discover tools when users connect” workflow is **Postgres-only**, explicitly stated in 1.5.1. |
| `2026-10-08-notifications` | **Missing prerequisite.** Inbox behavior is supported, but the inbox is **Postgres-only**; its navigation is hidden on DuckDB. Add that requirement. |

The largest systematic defect comes directly from `CONSOLIDATION.md`: **“Merged entries keep the first availability date.”** That is only defensible when later clauses carry their own dates. Otherwise the timeline attributes later functionality to an earlier release.

Additional wrong or overstated entries found:

| Entry ID | Correction |
|---|---|
| `2026-08-04-chat-approvals` | Mutating MCP-tool coverage arrived **1 Sep**, not 4 Aug. Replace “any tool that changes something” with “tools that require approval”; pre-approved unattended tools and wallet purchases are counterexamples to the universal claim. |
| `2026-08-06-uploads-in-library` | “Any file can be previewed” is too broad: preview behavior depends on format. Add the chat prerequisite to the chat-upload portion. English “two files … dropped together” also differs from the source and Czech: **drop one file onto another**. |
| `2026-08-12-chat-charts` | Expand/copy/save controls arrived **4 Sep**. Charts themselves arrived 10 Aug, diagrams 12 Aug. Separate those milestones or date the controls explicitly. |
| `2026-08-14-jira-data` | Internal/public comment distinction arrived **18 Aug**; the corrected oldest-comment pagination arrived **19 Aug**; protection against losing a month arrived **17 Aug**. “Jira data is complete” is an unjustified blanket guarantee. Name the specific defects fixed. |
| `2026-08-14-simulate-a-person` | “Shows what their Library contains” arrived **20 Aug**, 0.84.2. |
| `2026-08-15-definition-sources` | Snowflake adapter: **19 Aug**; Databricks unified adapter: **28 Aug**; six-hour unified refresh: **1 Sep**. The current combined sentence is not a 15 Aug capability. |
| `2026-08-18-definitions-page` | The named **Definitions** page, Models/Metrics/Glossary tabs and unified search are **3 Sep** changes. August delivered model browsing. |
| `2026-08-19-mcp-sources` | Guided builder/source-wide grants arrived **30 Aug**; write tools defaulting off and the single registration path arrived **31 Aug**. August 19 only supports granting mutating tools. |
| `2026-08-31-sharepoint-permissions` | Four-hour refresh is **1 Sep**; site-group mapping is **4 Sep**. “Only documents they could open in SharePoint” needs qualification: mappings are administrator-maintained and permissions are periodically synchronized. |
| `2026-09-01-chat-attachments` | Drag-and-drop plus PPTX/RTF acceptance arrived **16 Sep**. September 1 supports clipboard paste and access to mid-conversation uploads. |
| `2026-09-16-session-analysis` | Topic clustering arrived **23 Sep**, needs its own switch and the embeddings/rich-image dependencies. Restrict “without personal data” to the source’s claim about extracted facets; do not imply the underlying conversations or drill-through contain none. |
| `2026-10-01-group-sync` | **Not an unconditional 15-minute guarantee.** Active Google users’ requests trigger refresh when the previous refresh is older than 15 minutes; the triggering request uses the old snapshot, failures retain it. **Postgres-only.** |
| `2026-10-06-chat-memory` | The management page arrived **8 Oct**. Approval is the default `propose` behavior; `auto` mode also exists. Say “By default, proposed notes wait for your approval,” and identify the supported chat engine. |
| `2026-10-06-agent-files` | Signed links and synchronous-session file access come from **7 Oct fragments**, not the 6 Oct release. Full listing APIs still expose more than deliverables; distinguish the curated answer list from full file browsing. |
| `2026-10-06-agent-sharing` | “Uses each person’s own sign-in” is only the default for applicable per-user connections. Owners can select **My account** or **Nobody else**. Those choices and **Shared with you** arrived **8 Oct**. |
| `2026-10-06-session-transcripts` | “Uploads happen only at session end” is false: manual `agnes push` remains possible. Say **automatic upload moved to SessionEnd**. Explicitly state export defaults **on**, including older workspaces when updated, and retention defaults to **forever**. |
| `2026-10-08-tool-secrets-masked` | Scope the claim to **sensitive header values in displayed/copied tool content**. The source explicitly says stored content and what the agent sees are unchanged. It is not universal secret removal. |
| `2026-10-08-chat-sandbox-key` | Scope the required action to the affected **Kai/E2B deployment/module upgrade**. Add Postgres and the operator’s apply/restart step. Saving the key alone does not apply it to the running engine; not every chat installation is affected. |

Additional checks that passed: `2026-09-03-service-accounts`, `2026-09-16-viewer-identity`, and `2026-10-01-token-expiry`. The core audit-retention change in `2026-08-25-audit-retention` is supported; its optional retention extensions belong to 28 Aug.

**2. Coverage**

These are significant omissions, not requests to reproduce the technical changelog.

| Missing change | Source and recommended treatment |
|---|---|
| **Real macOS desktop chat** | **1.4.0 Added**, “Agnes for macOS gains a real chat screen,” plus Library/Agents/Chats parity. Add a launch entry. `2026-09-19-terminal-conversations` does not cover a desktop application. |
| **Manage schedules together, edit them and Run now** | **1.4.0 Added**. A substantial new business workflow beyond `2026-08-18-schedules`; restore the dropped schedule-management entry. |
| **Artifact forms collect reader responses** | **1.5.0 Added**. This turns publishing into structured participation. Neither the artifact launch nor live-data card covers it. |
| **Reusable document types and writing styles** | **1.5.0 Added**: gallery, examples, custom publishing and draft checks. Add a plain-language entry about consistent reports and documents. |
| **Cancel an agent run from its page** | **8 Oct**, `3583-agent-run-cancel-button.md` and related fragments. Add with **Admin turns on**, Postgres and the distinction between “stop requested” and “stopped.” |
| **Share a spending budget with people/groups** | **9 Oct**, `wallet-allowed-spenders.md` and `x402-v4-sharing-ui.md`. Major extension beyond `2026-10-06-agent-wallet`: identify whose allowance pays and whose purchases recipients can see. |
| **Use an artifact as an agent’s instructions** | **8 Oct**, `agent-voice-calls.md`. Consolidation says “no user outcome yet,” but the source explicitly provides API/CLI configuration and behavior in chat and calls. Publish with the voice-switch and access prerequisites. |
| **Corporate-memory cutover and removal** | **8 Oct**, `corporate-memory-v2-retires-legacy.md` and `drop-legacy-memory-import.md`. Enabling v2 disables legacy collection/mining; automatic import is removed and untouched imported items are deleted. The new store does not yet deliver knowledge to agents. This consequential limitation cannot be hidden by dropping the launch card. |
| **BigQuery passthrough removes/quarantines local copies** | **1.5.1 Added**, around line 485. Add an action/consequence to `2026-10-08-bigquery-passthrough`, including unsupported shared-session contexts and connection setup requirements. |
| **Admin chat sandboxes lose admin authority** | **1.5.1 Changed**. A meaningful governance and workflow change, not an “admin knob.” Explain that administrative work must use an authorized human surface. |
| **Snowflake’s new-connection default becomes key-pair authentication** | **1.0.0 Changed**. Add to `2026-08-18-snowflake` as a separately dated change; existing password connections remain unchanged. |
| **System light/dark preference becomes the default** | **1.5.0 Changed**. Include a short changed-default entry or dated addition to the appearance card. |
| **New artifact versions inherit their design system** | **1.5.0 Changed**, explicitly breaking. Explain how authors deliberately remove it; omission no longer removes styling. |
| **Fact/graph terminology and command/config migration** | **1.4.0 Changed**. Add a small migration notice linked to `2026-08-28-fact-graph`; the source explicitly instructs users to rename settings before the compatibility fallback is removed. |
| **Builder follow-up suggestion chips removed** | **1.0.0 Removed**. Consolidation records the earlier changed behavior but misses the removal. Scope this to the builder assistant rather than all chat suggestions. |

Two dropped correctness fixes also meet the editorial inclusion rule: closed Jira tickets receiving correct SLA results (`jira-sla-poll-unsettled-done.md`), and rejected/review-pending collection files no longer answering from stale extracted text (`sr-m25-stale-chunks.md`).

**3. Status badges versus switch defaults**

The baseline badges are mostly right. The main error is incomplete dependency information.

- **`2026-08-30-agent-builder`:** `Available` is misleading for the promised live Preview. `chat` defaults false. Split basic editing from live testing, or badge the combined card **Admin turns on**.
- **`2026-08-06-uploads-in-library`:** Library functionality can stay Available, but the chat-upload clause needs the chat prerequisite.
- **`2026-08-28-fact-graph`:** the badge is correct, but one vague “Document facts” requirement hides two off-by-default capabilities: `graph` and `extraction_facts`.
- **`2026-09-16-session-analysis`:** correctly Admin turns on. Topic grouping requires the separately disabled `session_analysis_clustering` capability and extra dependencies.
- **`2026-10-06-chat-memory`:** correctly Admin turns on; both `chat` and `chat_user_memory` default false.
- **`2026-10-08-notifications`, `2026-10-08-mcp-catalog`, `2026-10-01-group-sync`:** Available is compatible with the editorial definition, **provided their Postgres prerequisites are stated**.
- **`2026-08-15-stack-auto-membership`: apparent mismatch only.** The registry literal is false, but `app/instance_config.py::get_stack_auto_membership()` uses the redesign preset, which resolves true. **Keep Available.**
- Artifacts, hosted apps, SharePoint, access policies and inbound triggers correctly use Admin turns on. Wallet and voice correctly use Experimental. `agent_profiles=True` supports the general Available convention for agent management.

Do not confuse `features.news_enabled=False` with the separate `/whats-new` release reader: it does **not** invalidate `2026-10-01-user-documentation`.

**4. Business readability and Czech**

There is too much implementation vocabulary for someone returning from holiday.

Move these into a compact **technical actions** appendix rather than standalone business cards:

- `2026-08-08-pull-needs-workspace`
- `2026-08-27-agent-api`
- `2026-09-16-connection-cli`
- `2026-09-16-mcp-paged-results`
- `2026-10-01-cli-aliases`
- `2026-10-07-sql-access-gate`
- `2026-10-08-chat-sandbox-key`

Keep the actions discoverable; do not silently drop breaking changes.

Concrete rewrites:

| ID | Better business wording |
|---|---|
| `2026-10-08-grant-tier` | “Data shared with your group now opens correctly.” Remove “tier” and database details from the summary. |
| `2026-09-19-policied-pull` | “Download the rows you are allowed to see.” “Policied” is poor English. |
| `2026-08-18-validate-query` | “Check a data query against your agreed business definitions.” Explain what a warning means. |
| `2026-10-08-mcp-catalog` | “Connect business tools from a searchable catalog.” Introduce MCP in secondary text. |
| `2026-09-01-ai-cost` | “See AI spending by person, agent and task.” Replace “workload” and “Postgres app-state” in reader prose. |

Five Czech spot-checks:

| ID | Finding and suggested correction |
|---|---|
| `2026-09-01-ai-cost` | The Czech for “the overviews **break it down**” is awkward business jargon. Suggested meaning: “Admin overviews show costs by task, agent, person and model.” |
| `2026-09-23-metrics-for-chat-agent` | The Czech for “agents calculate…” / “the chat will use…” promises correctness the source does not establish. Suggested meaning: **“Agents can read your official metric definitions.”** |
| `2026-10-01-live-data` | The Czech for “you choose … or let…” mixes grammatical constructions. Suggested meaning: “You can show the same data to everyone, or show each reader only the data they can access.” |
| `2026-10-06-agent-wallet` | The Czech for “within a budget you set” and “turns on and tops up” sounds translated. Suggested meaning: “Agents can pay for online services up to a limit you set.” Then “An admin turns the feature on and adds funds to the wallet.” |
| `2026-10-08-notifications` | The Czech for “replies from watches,” “the bell counts only,” and “waiting queues” is opaque. Suggested meaning: “Notifications holds requests, replies and alerts. The Needs you section shows what needs your response; the bell shows its count too.” |

Diacritics are generally good. Naturalness, unexplained English terms and overconfident translation are the weaknesses.

**5. Privacy and source integrity**

- **Rendered hostname exposure:** every product link in the bilingual reader contains `artifacts.agnes.keboola.dev` and an artifact share identifier. This is a concrete deployment hostname, contrary to the editorial ban on deployment/internal names. It is not evidence of a leaked secret, but it is not deployment-neutral. See [the first rendered link](/Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/artifact-sharing-presentation-mode-17b519/docs/product/product-pages/news/out/whats-new.md:17).
- **Internal identifiers remain in `source_refs`:** `2026-10-08-mobile` retains three `3578-…` filenames; `2026-10-08-per-user-credential-fail-closed` retains `sr-m05-…`. The claimed identifier stripping is inconsistent.
- **Five source paths were invented by stripping prefixes:**

| Entry | Stored nonexistent path | Actual Git path |
|---|---|---|
| `2026-10-06-agent-files` | `changelog.d/session-files.md` | `changelog.d/teag-234-session-files.md` |
| Same | `changelog.d/review-fixes.md` | `changelog.d/teag-234-review-fixes.md` |
| `2026-10-06-agent-sharing` | `changelog.d/owner-agent-sharing.md` | `changelog.d/teag-292-owner-agent-sharing.md` |
| Same | `changelog.d/access-waiting-shares.md` | `changelog.d/teag-369-access-waiting-shares.md` |
| Same | `changelog.d/shared-agents-recipients.md` | `changelog.d/teag-292-shared-agents-recipients.md` |

A commit SHA helps reconstruct the evidence; it does not make a nonexistent filename correct. Preserve exact private provenance separately and publish sanitized references that do not pretend to be repository paths.

I found **no customer/person names, email addresses or secrets in the checked JSON reader fields or quoted source references**. Names in the underlying technical sources were not copied into those fields. Keboola, Snowflake, GitHub and similar product names are legitimate vendor references here.

**6. Top 10 fixes, ranked**

1. **Correct shared-agent authority claims:** `2026-08-27-agent-sharing`, `2026-10-06-agent-sharing`. Distinguish owner scope, caller row policies and connection sign-in identity.
2. **Remove absolute privacy guarantees:** `2026-10-06-session-transcripts`, `2026-10-08-tool-secrets-masked`, `2026-08-29-sharepoint`, `2026-09-16-session-analysis`.
3. **Fix the consolidation dating rule.** Preserve later milestones explicitly; prioritize facts extraction, cost reporting, agent building, file delivery and sharing.
4. **Restore corporate-memory cutover/removal coverage.** State disabled legacy behavior, deleted imports and the new store’s current delivery limitation.
5. **Repair the five false source paths** and separate publishable references from exact private provenance.
6. **Fix group-refresh wording and prerequisites:** `2026-10-01-group-sync`; add missing Postgres requirements to Notifications and MCP member access.
7. **Restore major omitted workflows:** macOS chat, schedule management, artifact forms/document styles, run cancellation and shared spending budgets.
8. **Complete required-action notices:** BigQuery passthrough local copies, graph migration and the narrowly applicable Kai/E2B key migration.
9. **Remove the deployment hostname from the portable reader**, or explicitly change the editorial policy if this publication is intentionally deployment-specific.
10. **Rewrite the business and Czech copy**, starting with the metrics correctness promise and the five Czech examples above.