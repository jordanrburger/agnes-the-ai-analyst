# Agnes documentation

Index of all documentation, organized by who needs it. New here? Start with the
row that matches your role.

| You are… | Start with |
|----------|-----------|
| **Analyst** — using Agnes to query data | [`QUICKSTART.md`](QUICKSTART.md), then [`HOWTO/`](HOWTO/) |
| **Operator** — deploying & running an instance | [`PLATFORM_SETUP.md`](PLATFORM_SETUP.md) |
| **Developer** — working on Agnes itself | [`../ARCHITECTURE.md`](../ARCHITECTURE.md) + [`architecture.md`](architecture.md) |

---

## For analysts

Using the platform to analyze data.

- [`QUICKSTART.md`](QUICKSTART.md) — local setup + first sync
- [`HOWTO/`](HOWTO/) — task-oriented cookbook (querying, snapshots, common workflows)
- [`DATA_SOURCES.md`](DATA_SOURCES.md) — data source connectors (Keboola, BigQuery, CSV) and how tables surface
- [`metrics/`](metrics/) — canonical business-metric definitions (YAML)
- [`semantic-layer.md`](semantic-layer.md) — Apache Ossie documents as the canonical semantic layer: sources, adapters, ownership, export
- [`HEADLESS_USAGE.md`](HEADLESS_USAGE.md) — PAT auth for CI / headless clients
- [`cli-multiple-instances.md`](cli-multiple-instances.md) — one CLI, several instances: named CLI profiles, one per instance, and why `AGNES_SERVER` alone does not switch
- [`api-reference.md`](api-reference.md) — REST API reference by area, with the gates and error codes each endpoint uses
- [`cli-library.md`](cli-library.md) — `agnes library …`: one derivation behind the `/library` page, `GET /api/library*` and the CLI
- [`issue-reporting.md`](issue-reporting.md) — "Report a problem": what the
  web dialog attaches automatically, privacy, `agnes issue …` /
  `agnes admin issue …` CLI, MCP tools, and the operator webhook mirror
- [`../clients/macos/README.md`](../clients/macos/README.md) — the native,
  CLI-backed macOS client for end users: the web's rail, chat, Library,
  Agents, capabilities, theme and Expert mode
- [`cli-chat-jsonl.md`](cli-chat-jsonl.md) — `agnes chat --jsonl`: the
  machine-readable session protocol for desktop/editor clients

## For operators

Deploying, configuring, and running an Agnes instance.

- [`PLATFORM_SETUP.md`](PLATFORM_SETUP.md) — **the day-2 operator playbook** (marketplaces, scheduler cadence, telemetry, privacy posture, daily routine)
- [`computers.md`](computers.md) — computers: the Incus host, the `computers-runner` sidecar, the image, kind and KVM, capacity, backups of the home volumes and the screen relay's security
- [`ecosystem-map.md`](ecosystem-map.md) — bird's-eye view of all 5 tiers (OSS + infra + marketplace + initial-workspace + legacy)
- [`ONBOARDING.md`](ONBOARDING.md) — end-to-end Terraform deployment into a new GCP project
- [`DEPLOYMENT.md`](DEPLOYMENT.md) — picks between the Terraform and Docker Compose paths
- [`on-prem-deployment.md`](on-prem-deployment.md) — the ordered runbook for the Docker Compose path on infrastructure you own: phases, the silent-failure traps, and an egress inventory for a security review
- [`CONFIGURATION.md`](CONFIGURATION.md) — `instance.yaml`, env vars, per-instance options
- [`state-dir.md`](state-dir.md) — persistent data layout (`data` + `state` tiers, mount layouts, migration)
- [`postgres-cutover-runbook.md`](postgres-cutover-runbook.md) — moving app-state from DuckDB to Postgres on a live instance: preflight, cutover, rollback
- [`migrations.md`](migrations.md) — Alembic revisions, the frozen DuckDB ladder, and the recipe for a Postgres-only feature
- [`jobs-classification.md`](jobs-classification.md) — every scheduler row and whether it runs through the job queue or as a synchronous HTTP call
- [`leak-matrix.md`](leak-matrix.md) — persona × resource leak sweep against a live instance (`scripts/leak_matrix.py`)
- [`power-bi-access-inventory.md`](power-bi-access-inventory.md) — read-only inventory of a client's Power BI RLS roles, filters, app access and source tables, with the tenant-admin runbook (`scripts/pbi_access_inventory.py`)
- [`runbooks/892-spurious-rollback.md`](runbooks/892-spurious-rollback.md) — incident runbook: a post-merge smoke test that failed for reasons other than the image
- [`runbooks/wal-recovery.md`](runbooks/wal-recovery.md) — incident runbook: recovering `system.duckdb` from a WAL-replay failure
- [`runbooks/incident-bundle.md`](runbooks/incident-bundle.md) — incident runbook: collecting a redacted evidence bundle (restarts, OOM, stalls, Postgres, audit log) for a time window on the VM
- [`runbooks/querying-production-db.md`](runbooks/querying-production-db.md) — runbook: `EXPLAIN` first, read-only and with a `statement_timeout`, before any query on a production database
- [`runbooks/brain-performance.md`](runbooks/brain-performance.md) — runbook: time the Brain pages and their API calls on a live instance in a real browser, find why the slow ones are slow, report fixes
- [`runbooks/desktop-web-chat-gap.md`](runbooks/desktop-web-chat-gap.md) — runbook: measure from `llm_calls` whether the desktop client's better answers are an agent-profile difference
- [`branding.md`](branding.md) — rebranding an instance with a brand file (`AGNES_BRAND_FILE` / `instance.brand_file`): colours, shell, logos, the contrast warnings
- [`../SECURITY.md`](../SECURITY.md) — threat model, trust boundaries, known limitations, operator security checklist
- [`RBAC.md`](RBAC.md) — access control: groups, members, resource grants
- [`embedded-pages.md`](embedded-pages.md) — the reviewed list of older pages Agnes may frame inside its own Inbox pane, and the rule that keeps every other page unframeable
- [`facts-fragmentation-audit.md`](facts-fragmentation-audit.md) — read-only report on duplicate nodes in the fact graph: surplus nodes per type, which clusters span disjoint collections, and what today's ingest rules already catch
- [`facts-quality-report.md`](facts-quality-report.md) — read-only before-and-after measure of Knowledge Graph quality: counts, known Entities, named checks and a capped evidence sample, with what each number can't tell you
- [`table-access-policies.md`](table-access-policies.md) — per-table SQL policies: row filtering + column masking by caller identity
- [`source-permissions.md`](source-permissions.md) — BigQuery passthrough: reads under each person's own Google credential, refusals and their next steps
- [`user-documentation.md`](user-documentation.md) — the end-user guide shipped in every instance (`app/user_docs/`, served at `/documentation`): page format, the per-instance rules, and how to keep it true
- [`artifacts.md`](artifacts.md) — publish self-contained HTML/Markdown documents to a stable link: enabling (host, DNS, bucket), sharing, versions/proposals/review, design systems, agent surfaces, security model, GC
- [`workflows.md`](workflows.md) — declarative workflows stored as Artifacts: the language, the action contracts, the validator, and the data-model rules (identity, approvals, receipts, budget, lifecycle) behind the `agent_workflows` switch
- [`document-sources.md`](document-sources.md) — the contract for a connector that hands over documents (Confluence, a wiki, a file share): what it implements, what the shared runner does, and what stays open
- [`sharepoint-extraction.md`](sharepoint-extraction.md) — operator walkthrough: SharePoint from zero to the first crawl (enable, connect, preview redaction, run, scale, optional LLM stages)
- [`sharepoint-purview-labels.md`](sharepoint-purview-labels.md) — keeping SharePoint files out by Purview sensitivity label: settings, the audit-first pilot, and the command or query that proves each acceptance criterion
- [`sharepoint-delta-and-permissions.md`](sharepoint-delta-and-permissions.md) — empirical reference: what the Graph delta feeds (drive, folder, list, sites) report for every content and permission action, what they hide, how to reconcile, and the SharePoint permission model (principals, roles, layers)
- [`anonymization.md`](anonymization.md) — file-source anonymize-in-front pipeline: what the connect wizard's checkbox does, the per-instance key, and "requested" vs. "declared" badge semantics
- [`unstructured-data-permissions.md`](unstructured-data-permissions.md) — permissions on documents: Collections as the permission unit, per-file grants, audience classes, SharePoint ACL mirroring, Entra/Agnes groups, and the limits to state up front
- [`sharepoint-document-access.md`](sharepoint-document-access.md) — SharePoint document-level access: the collection and document read models, who may read a document, freshness and membership latency, the switching runbook, connection removal and troubleshooting; what "mirroring SharePoint permissions" means today (the `document` read model)
- [`sharepoint-acl-current-implementation.md`](sharepoint-acl-current-implementation.md) — **superseded** by `sharepoint-document-access.md`; the implementation as of 2026-09-25, code-verified: SharePoint document → chunks → fact graph, where SharePoint ACLs are and are not enforced, and the known gaps. For what must be in place for SharePoint permissions to apply today, read the checklist in `app/user_docs/admin-sharepoint.md` (*What must be in place for SharePoint permissions to apply*)
- [`auth-google-oauth.md`](auth-google-oauth.md) — Google OAuth setup + operator gotchas, incl. Internal vs. External audience
- [`auth-google-oauth-customer-setup.md`](auth-google-oauth-customer-setup.md) — Google sign-in registered by the customer in their own Cloud project: what to exchange with their Google admin
- [`auth-microsoft-oauth.md`](auth-microsoft-oauth.md) — Microsoft Entra ID OAuth setup, single-tenant enforcement + trust model
- [`auth-sso-entra.md`](auth-sso-entra.md) — external SSO sign-in (runtime-configured OIDC; the `entra` preset): setup checklist, trust model, identity capture
- [`auth-sso-okta.md`](auth-sso-okta.md) — external SSO sign-in through Okta (the `okta` preset, and `generic` for any other OIDC issuer): Okta-side setup, issuer pinning, `sub` as the identity, how it combines with Google sign-in and the Okta group source
- [`auth-mcp-edge-identity.md`](auth-mcp-edge-identity.md) — an identity-aware edge proxy (e.g. Cloudflare Access) in front of the MCP endpoint: assertion header, `mcp_edge_identity` keys, read-only tool profile, audit, trust model
- [`auth-groups.md`](auth-groups.md) — Google Workspace group sync
- [`auth-group-sources.md`](auth-group-sources.md) — Okta and Microsoft Entra ID group sources: service app setup, identity matching, outcomes
- [`admin/query-modes.md`](admin/query-modes.md) — table registration query modes, and `server_only` for queryable-but-never-distributed tables
- [`admin/collections-vs-data-packages.md`](admin/collections-vs-data-packages.md) — uploading files vs. registering a live source
- [`admin/better-search-setup.md`](admin/better-search-setup.md) — set up better search on an instance: model server host, `search.*` settings, the API key, the switch, how to check it and turn it off
- [`agents.md`](agents.md) — running agents unattended: inbound webhook triggers (GitHub, Linear, signed scripts)
- [`agent-recipes/announcement-drafting-agent.md`](agent-recipes/announcement-drafting-agent.md) — recipe: a Slack-routed, CMS-drafting autonomous agent from Agnes primitives
- [`agent-recipes/autonomous-coding-agent.md`](agent-recipes/autonomous-coding-agent.md) — recipe: a ticket-to-pull-request coding agent with its own credentials, signed tracker triggers, unattended approvals and an execution profile
- [`agent-recipes/retrospective-loop.md`](agent-recipes/retrospective-loop.md) — recipe: report what became of an autonomous agent's pull requests, score its sessions on it, and have it propose (human-approved) memories
- [`agent-credentials.md`](agent-credentials.md) — credentials an agent holds in its own right: binding kinds, who may manage them, and what changes at the MCP forward
- [`agent-setup-prompt.md`](agent-setup-prompt.md) — customize the `/setup` page banner
- [`agent-workspace-prompt.md`](agent-workspace-prompt.md) — customize the generated analyst `CLAUDE.md`
- [`initial-workspace-override.md`](initial-workspace-override.md) — per-instance analyst-workspace skeleton override
- [`curated-marketplace-format.md`](curated-marketplace-format.md) — authoring `marketplace-metadata.json` for curated marketplaces
- [`observability.md`](observability.md) — structured logs, metrics, and what each carries
- [`session-telemetry-managed-machines.md`](session-telemetry-managed-machines.md) — pointing Claude Code and Codex on managed machines at the server's OTLP endpoint: token kinds, `managed-settings.json` and Codex machine-wide config, attribution and identity assignment
- [`session-analysis.md`](session-analysis.md) — on-instance conversation facet extraction: corpora, config, incremental caching, reconciliation rules, cost
- [`session-sensitivity-provider-contract.md`](session-sensitivity-provider-contract.md) — the contract an organization's own session sensitivity provider implements
- [`session-sensitivity-audit.md`](session-sensitivity-audit.md) — session sensitivity for auditors: what is rated, when, who reads what, erase, errors, reproduction
- [`corporate-memory-v2.md`](corporate-memory-v2.md) — corporate memory (the only store since the legacy `knowledge_items` store was removed in M7 part B, #3838): the item store, the review queue, the `memory_domain_curation` grant, the hourly improvement agent and delivery. The legacy governance design and v1 ADR are in [`archive/`](archive/README.md)
- [`gcp-logging.md`](gcp-logging.md) — shipping container logs to Google Cloud Logging (fluentd driver + Ops Agent)
- [`datadog-logging.md`](datadog-logging.md) — shipping container logs to Datadog instead (json-file driver + host agent)
- [`otel-collector.md`](otel-collector.md) — sending VM monitoring to an OpenTelemetry backend, next to Datadog
- [`load-testing.md`](load-testing.md) — measuring a live instance under concurrent load: throwaway identities, a journey driven over the web-chat WebSocket, and the server-side capture the dashboards cannot see
- [`operator/news-content-guide.md`](operator/news-content-guide.md) — editorial guidelines for in-app news content
- [Cloud-hosted Claude Code](cloud-chat.md) — zero-install web + Slack
  surfaces with the full Agnes harness.
- [`chat-keyless-auth.md`](chat-keyless-auth.md) — keyless LLM auth for chat via
  Workload Identity Federation (no static `ANTHROPIC_API_KEY`); opt-in.
- [`native-runtime-workspace-transfer.md`](native-runtime-workspace-transfer.md) —
  how migrated Kai conversations continue on native chat, and checking that none
  is left waiting for its workspace.

## For developers

Working on the Agnes codebase.

- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) — high-level system overview (the summary), opening with the layered platform diagram
- [`diagrams/`](diagrams/) — the architecture figures: three layered views (platform, analyst loop, query routing) and five [C4](https://c4model.com/) views (context, containers, and components for the application, data plane and agent runtime), all generated by [`../scripts/dev/gen_architecture_diagrams.py`](../scripts/dev/gen_architecture_diagrams.py)
- [`architecture.md`](architecture.md) — detailed architecture reference (module map, extract.duckdb contract, components)
- [`product/vision.md`](product/vision.md) — product vision and design envelope (MVP draft): observed facts plus the open product decisions V1–V11
- [`product/personas.md`](product/personas.md) — invented people and situations, backed by the local demo world, for walking a journey through Agnes as someone with a goal
- [`../CLAUDE.md`](../CLAUDE.md) — hard rules and a routing map for AI agents changing this repo
- [`codex-development.md`](codex-development.md) — developing Agnes with Codex: trust, hooks in worktrees, the generated kit layer, known gaps
- [`development.md`](development.md) — logging, request correlation, debug toolbar
- [`event-loop.md`](event-loop.md) — keeping blocking and CPU-heavy work off the asyncio event loop: how to offload, what the move changes, finding offenders
- [`feature-flags.md`](feature-flags.md) — canonical feature-flag convention (`feature_enabled`, the `FEATURE_FLAGS` registry, admin inventory)
- [`superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`](superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md) — the web frontend direction: language-agnostic contracts (brand schema, UI vocabulary, typed OpenAPI) under a React + TypeScript SPA replacing Jinja pages route by route
- [`local-development.md`](local-development.md) — `LOCAL_DEV_MODE` setup (what's mocked vs. real)
- [`frontend-gates.md`](frontend-gates.md) — the frontend accessibility, layout and guard gates (`web/gates/`): the rendering contract, the gate manifest in `web/pages/`, the shrink-only a11y allowlist, running them locally
- [`RELEASING.md`](RELEASING.md) — release process, deploy workflows, CI quirks
- [`container-images.md`](container-images.md) — the private registries every image comes from, how a bumped version reaches them, the approved manual-copy procedure and the references still to migrate
- [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) — pre-merge checks for bootstrap-path changes
- [`frontend-spa.md`](frontend-spa.md) — React SPA pages: the shell, `web/pages/`, the patterns, adding a page.
- [`ux-principles/`](ux-principles/) — UX principles: user-facing rules every UI change follows, one entry per principle with its enforcement and known gaps; the agent index is `.claude/rules/ux-principles.md`.
- [`prototyping-for-designers.md`](prototyping-for-designers.md) — for designers and product owners: a clickable prototype in the local Agnes by talking to the coding agent, persona walkthroughs and the handoff
- [`prototype-handoff.md`](prototype-handoff.md) — for the frontend developer who takes over a prototype: what the `proto/*` branch carries, comparing it with the catalogue, recording acceptance or blockers, expiry and archive
- [`marketplace.md`](marketplace.md) — Claude Code marketplace ingestion + re-serving internals
- [`global-distribution.md`](global-distribution.md) — Agnes skills + data in every repository (user-scope layer, remote MCP, fleet managed settings)
- [`clients.md`](clients.md) — local coding clients (Claude Code, Codex): capability table, what each adapter writes, hooks review, CLI access, sessions, adding a client
- [`superpowers/specs/2026-08-15-agnes-desktop-agent-cockpit-prd.md`](superpowers/specs/2026-08-15-agnes-desktop-agent-cockpit-prd.md) — PRD: developer-first desktop cockpit, agent-as-code, inspectable runs, and managed local sandbox
- [`superpowers/plans/2026-08-15-macos-desktop-mvp-v2.md`](superpowers/plans/2026-08-15-macos-desktop-mvp-v2.md) — implementation plan: CLI-backed Agent Runs cockpit, structured AG-UI inspection, and request-scoped process lifecycle
- [`superpowers/specs/2026-09-03-datadog-host-monitoring-design.md`](superpowers/specs/2026-09-03-datadog-host-monitoring-design.md) — design: opt-in Datadog host monitoring for a customer-instance VM (host, disks, containers, Postgres side-cars, TLS, watchdog bridge)
- [`superpowers/plans/2026-09-03-datadog-host-monitoring.md`](superpowers/plans/2026-09-03-datadog-host-monitoring.md) — implementation plan: module inputs, agent artifacts, startup-script blocks, watchdog markers, consumer-root recipe
- [`superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md`](superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md) — design: agent profiles + agent-as-API (sessions, memory, webhooks, budgets)
- [`superpowers/specs/2026-08-17-agent-schedules-design.md`](superpowers/specs/2026-08-17-agent-schedules-design.md) — design: scheduled runs for agent profiles (cron-like cadences, run-due sweep, owner CRUD)
- [`superpowers/specs/2026-10-20-organization-directory-and-capability-catalog-design.md`](superpowers/specs/2026-10-20-organization-directory-and-capability-catalog-design.md) — design: the organization directory (units, memberships, reporting lines, sources with validity), capabilities of people and agents confirmed by both sides, and the catalog that routes help and delegation by capability
- [`superpowers/specs/2026-07-21-data-apps-design.md`](superpowers/specs/2026-07-21-data-apps-design.md) — design: hosted data apps (push-to-deploy, apps-runner sidecar)
- [`planning/configuration-surface-map.md`](planning/configuration-surface-map.md) — map of every configuration and secret surface: layers, precedence, where env vars come from, the fleet, and findings ([drawing](planning/configuration-surface-map.html))
- [`superpowers/specs/2026-09-21-single-source-config-design.md`](superpowers/specs/2026-09-21-single-source-config-design.md) — proposal: one store, one write path, a bootstrap-only environment tier, the fleet writing through the API ([drawing](superpowers/specs/2026-09-21-single-source-config.html))
- [`STORE_GUARDRAILS.md`](STORE_GUARDRAILS.md) — flea-market upload guardrails (static checks + LLM review)
- [`llm-routing.md`](llm-routing.md) — design: provider-agnostic LLM routing
- [`sample-data.md`](sample-data.md) — sample data generator (e-commerce schema, size presets)
- [`theme-reference.html`](theme-reference.html) — web UI theme/color reference
- [`../dev_docs/`](../dev_docs/) — **server/developer-internal docs** (not synced to analyst machines): server ops, disaster recovery, security audit, design system, Telegram bot

Code-adjacent READMEs: [`../connectors/jira/README.md`](../connectors/jira/README.md),
[`../scripts/README.md`](../scripts/README.md).
Agent skill files: [`../cli/skills/`](../cli/skills/).

## Other

- [`../CHANGELOG.md`](../CHANGELOG.md) — full change history (Keep-a-Changelog format)
- [`archive/`](archive/) — historical planning artifacts and superseded docs; not maintained, see [`archive/README.md`](archive/README.md)
