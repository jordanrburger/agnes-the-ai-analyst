# News consolidation — 2026-08-01 to 2026-10-09

Input: 327 draft entries in six period files (`drafts/`). First output: `news.json`, 139 entries (23 major), reviewed through `d3c08cbc1e`. After the Astra review (last section): 160 entries (24 major), reviewed through `7191f4b141`; statuses checked against `app/switches.py` at that commit.

Draft numbers below (`#n`) count entries in file order a→f, as the drafts list them.

## Conventions applied

- Status = what a reader sees on a default instance. Anything inside web chat, Artifacts or hosted data apps (all off by default) is **Admin turns on**, and `requires` names the parent. Wallet and voice calls are **Experimental** (as on the product pages), with `requires` naming the switch.
- Agents (`agent_profiles` on) stay **Available**; only entries that are a web-chat surface take the chat parent.
- One `feature_key` per capability; a later entry survives only as a new delta (rule 6/7). Merged entries keep the first availability date, and every later clause in them carries its own date in the summary (see the revision below; the original rule without dated clauses was wrong).
- Links point to `<page>#<standard anchor>`; `p00-front` and `t-technical-deep-dive` links were remapped to the nearest pillar page. New and improved features link to `#can-do` unless admin-only (`#controls`).
- Operator actions that only touch environment variables or deployment were dropped from this business timeline (listed below). Two operator actions were kept because chat stops working without them (#41 chat engine, #327 sandbox key).
- `source_refs` quotes were stripped of issue numbers and ticket IDs. Fragment file names keep their exact repository path, ticket prefix included: `source_refs` is never published.

## Merged

- `2026-08-15-databricks` ← #43 2026-08-17-databricks-live (2026-08-17)
- `2026-08-15-definition-sources` ← #57 2026-08-19-warehouse-definitions (2026-08-19), #135 p03-semantic-sources-2026-09-01 (2026-09-01)
- `2026-08-12-chat-charts` ← #108 p01-chat-diagrams-2026-09-04 (2026-09-04)
- `2026-08-12-answer-sources` ← #107 p01-answer-sources-2026-09-05 (2026-09-05), #174 2026-09-16-citation-panel-improved (2026-09-16)
- `2026-08-04-chat-approvals` ← #109 p01-chat-approvals-2026-09-03 (2026-09-03)
- `2026-08-14-simulate-a-person` ← #94 2026-08-20-simulate-library (2026-08-20)
- `2026-08-06-publisher-trust` ← #25 2026-08-06-organization-verification (2026-08-06)
- `2026-08-14-jira-data` ← #47 2026-08-18-jira-data (2026-08-18)
- `2026-08-27-chat-files` ← #105 p01-chat-file-preview-2026-09-01 (2026-09-01)
- `2026-08-18-choose-agent` ← #175 2026-09-16-agent-landing-suggestions-improved (2026-09-16)
- `2026-08-20-library` ← #53 2026-08-30-library (2026-08-30)
- `2026-08-18-definitions-page` ← #138 p03-definitions-page-2026-09-03 (2026-09-03)
- `2026-08-28-fact-graph` ← #140 p04-document-facts-2026-09-02 (2026-09-02)
- `2026-08-30-fact-graph` ← #147 p04-library-topic-filters-2026-09-03 (2026-09-03)
- `2026-08-31-sharepoint-permissions` ← #145 p10-sharepoint-permissions-2026-09-01 (2026-09-01)
- `2026-08-27-agent-sharing` ← #71 2026-08-30-share-approval (2026-08-30)
- `2026-08-30-agent-builder` ← #185 2026-09-23-builder-conversation-improved (2026-09-23)
- `2026-08-19-mcp-sources` ← #81 2026-08-30-mcp-sources (2026-08-30)
- `2026-08-17-microsoft-signin` ← #87 2026-08-30-microsoft-group-sync (2026-08-30)
- `2026-08-30-access-page` ← #113 p10-access-page-2026-09-04 (2026-09-04)
- `2026-09-01-chat-attachments` ← #179 2026-09-16-chat-attachments-improved (2026-09-16)
- `2026-09-04-table-access-policies` ← #116 p10-access-policy-history-2026-09-04 (2026-09-04), #117 p10-access-policies-snowflake-2026-09-04 (2026-09-04), #118 p10-access-policy-disclosure-2026-09-04 (2026-09-04)
- `2026-09-01-ai-cost` ← #162 2026-09-16-ai-cost-new (2026-09-16), #163 2026-09-18-ai-cost-new (2026-09-18)
- `2026-09-04-keboola-sync` ← #46 2026-08-19-keboola-sliced-exports (2026-08-19)
- `2026-09-01-definitions-in-workspace` ← #136 p03-model-sharing-2026-09-01 (2026-09-01)
- `2026-09-16-report-a-problem` ← #156 2026-09-19-report-a-problem-improved (2026-09-19), #158 2026-09-23-report-a-problem-improved (2026-09-23)
- `2026-09-16-session-analysis` ← #160 2026-09-23-session-analysis-improved (2026-09-23)
- `2026-09-16-conversation-export` ← #165 2026-09-16-content-export-policy-changed (2026-09-16)
- `2026-09-16-document-search` ← #196 2026-09-16-folder-scoped-search-new (2026-09-16)
- `2026-10-01-artifacts` ← #223 2026-10-01-artifacts-people-sharing (2026-10-01), #228 2026-10-01-artifacts-watches-reminders (2026-10-01)
- `2026-10-01-unattended-runs` ← #234 2026-10-01-agent-unattended-approvals (2026-10-01)
- `2026-10-01-webhook-triggers` ← #279 2026-10-08-trigger-payload-filter (2026-10-08)
- `2026-10-01-user-documentation` ← #40 2026-08-27-web-guide (2026-08-27), #236 2026-10-01-whats-new (2026-10-01)
- `2026-10-06-agent-wallet` ← #253 2026-10-06-wallet-discovery (2026-10-06), #254 2026-10-06-wallet-mainnet (2026-10-06)
- `2026-10-06-chat-memory` ← #282 2026-10-08-memory-page (2026-10-08)
- `2026-10-06-okta` ← #289 2026-10-08-okta-sign-in (2026-10-08)
- `2026-10-06-session-transcripts` ← #265 2026-10-06-content-export-policy (2026-10-06)
- `2026-10-08-navigation` ← #284 2026-10-08-global-search (2026-10-08)
- `2026-10-08-mobile` ← #320 2026-10-08-chat-on-phones (2026-10-08)
- `2026-10-06-agent-sharing` ← #277 2026-10-08-shared-agent-sign-ins (2026-10-08), #299 2026-10-08-shared-with-you (2026-10-08)
- `2026-10-06-agent-files` ← #267 2026-10-06-agent-job-files (2026-10-06)
- `2026-10-07-sql-access-gate` ← #274 2026-10-06-bigquery-path-access (2026-10-06)

## Dropped

**Minor polish or a small delta of a capability already announced**

- #7 `2026-08-06-search-metrics-glossary` — Find metrics and glossary terms from the search box
- #8 `2026-08-15-chat-follow-ups` — Chat answers format as they stream and suggest one-click follow-ups
- #11 `2026-08-10-copy-transcript` — Copy a whole conversation to report a wrong answer
- #12 `2026-08-06-notify-long-runs` — Agnes offers to ping you when a long answer is ready
- #63 `2026-08-24-upload-formats` — Upload email and e-book files to collections
- #67 `2026-08-18-templates` — Start a new agent from an agent template
- #77 `2026-08-30-compose-plugin` — Build a plugin from skills already in the Library
- #85 `2026-08-30-connect-this-tool` — Ask the chat to help you connect another AI tool
- #90 `2026-08-25-change-password` — Change your own password
- #111 `p01-chat-history-2026-09-03` — Find every past chat and undo an archive
- #172 `2026-09-16-faster-first-answer-improved` — The first answer arrives sooner
- #176 `2026-09-16-follow-up-chips-changed` — Suggested follow-ups wait for you to send them
- #177 `2026-09-16-agent-questions-wait-improved` — When the agent asks you something, it waits instead of guessing
- #207 `2026-09-16-builder-files-improved` — Build a skill from your own files, with undo and a stop button
- #208 `2026-09-23-store-visibility-improved` — Make a published skill private, or public, after the fact
- #229 `2026-10-01-chat-deck-preview` — Preview PowerPoint decks right in the chat
- #230 `2026-10-01-agent-schedules-tab` — See, edit and test all your agent schedules in one place
- #240 `2026-10-01-chat-uploads-scoped` — A file you upload stays in its own conversation
- #243 `2026-10-01-marketplace-usage` — See how much each skill and plugin is used, filter by marketplace
- #245 `2026-10-01-file-knowledge-graph` — See what the knowledge graph learned from each file
- #248 `2026-10-01-activity-center` — A clearer personal Activity center
- #258 `2026-10-06-chat-image-gallery` — Images the agent creates appear in the chat
- #260 `2026-10-06-chat-data-overview` — Chat starts already knowing which data you can use
- #268 `2026-10-06-library-file-downloads` — Download originals from a collection; every spreadsheet sheet loads
- #278 `2026-10-08-chat-connect-prompt` — The chat tells you where to connect an account it needs
- #300 `2026-10-09-agent-tools-for-you` — See which of an agent's tools you can use before you run it
- #302 `2026-10-08-agent-run-transcript` — Read what an agent run said and did, and why it ended
- #307 `2026-10-08-artifact-cover-images` — Artifacts get cover images and link previews
- #308 `2026-10-09-readable-artifact-approvals` — Chat asks for approval of artifact actions in plain words
- #317 `2026-10-09-chat-running-indicator` — Reloading a chat mid-answer shows the answer is still coming
- #319 `2026-10-08-chat-typing-shortcuts` — Typing in chat no longer loses text or starts a new chat
- #322 `2026-10-08-cli-chat-sessions` — CLI chat keeps your session when the connection drops

**Narrow or launch-window fix with no lasting effect for a business reader**

- #29 `2026-08-12-read-a-file` — Agents can read a whole file and find it by its name
- #33 `2026-08-15-pull-reliability` — Downloading data with agnes pull is more reliable
- #39 `2026-08-17-ask-user-question` — The chat can ask you a question with options to pick
- #45 `2026-08-19-remote-table-reliability` — Live and scheduled tables that could not be read now work
- #54 `2026-08-24-column-descriptions` — Table columns show their descriptions
- #91 `2026-08-18-email-case` — Sign in works however you capitalize your email
- #106 `p01-chat-files-2026-09-05` — Files from a chat stay available after the session goes idle
- #110 `p01-chat-reliability-2026-09-04` — Web chat is more dependable
- #124 `p10-session-revocation-2026-09-02` — Changing a password signs out your other sessions
- #128 `p07-linked-apps-2026-09-04` — Publishing linked apps to a group now gives that group access
- #150 `p04-large-corpus-performance-2026-09-04` — Library and search stay fast on very large document sets
- #151 `p04-relationship-questions-2026-09-03` — Questions about how things relate are answered in one step
- #152 `p04-global-search-2026-09-03` — Global search finds tables and plugins again
- #180 `2026-09-18-chat-attachments-fixed` — Files attached in chat reach the agent again
- #200 `2026-09-23-memory-from-transcripts-fixed` — Company knowledge now learns from session transcripts
- #206 `2026-09-23-in-chat-preview-fixed` — The live app preview in chat works again
- #209 `2026-09-16-private-stays-private-fixed` — Private skills are no longer labeled as published by the organization
- #217 `2026-09-17-cli-auto-update-fixed` — The CLI keeps updating itself again
- #221 `2026-09-18-duckdb-lost-state-fixed` — Admin changes are no longer lost after a crash on DuckDB instances
- #275 `2026-10-06-collection-table-queries` — Tables built from uploaded files can be queried by people granted them
- #292 `2026-10-08-agent-run-deadline` — A queued agent run no longer starts hours late
- #306 `2026-10-07-collection-answers-complete` — Agents see all files of large collections, and no stale text
- #316 `2026-10-08-jira-sla-correct` — Closed Jira tickets get their correct SLA result
- #318 `2026-10-09-long-answers-stay-on-track` — Long answers keep to your request and say when they are paused
- #324 `2026-10-08-data-app-builder-plugin` — Building a data app from chat works on every engine

**Niche admin knob or admin tooling**

- #6 `2026-08-12-semantic-coverage` — Admins see why business metrics did not import, and can prune removed ones
- #15 `2026-08-04-admin-elevation-pause` — Admins can pause their own access to everything
- #26 `2026-08-06-required-items` — Admins can make organization skills and plugins required for a group
- #30 `2026-08-12-memory-approval-warning` — Approving a knowledge item warns that every agent will follow it
- #44 `2026-08-19-keboola-live` — Register Keboola tables as live tables from the web
- #49 `2026-08-21-package-tables-at-create` — Choose the tables while creating a data package
- #50 `2026-08-31-package-status` — Draft and Coming soon data packages behave as labelled
- #64 `2026-08-28-memory-governance` — Company memory settings now do what they say
- #78 `2026-08-23-retire-plugin` — Retire an outdated plugin in one step
- #88 `2026-08-30-external-sso` — Let another organization's people sign in with their own SSO
- #96 `2026-08-30-invite-into-group` — Invite someone straight into a group
- #99 `2026-08-30-upgrade-freeze` — Pause automatic upgrades before an important session
- #132 `p02-data-package-builder-2026-09-04` — Connect a missing source from inside the data package builder
- #142 `p04-extraction-formats-scale-2026-09-04` — More file types and large SharePoint sites indexed faster
- #143 `p04-extraction-monitoring-2026-09-05` — Check that every SharePoint document made it in
- #144 `p04-sharepoint-connect-2026-09-01` — Connecting SharePoint takes fewer workarounds
- #148 `p04-collection-management-2026-09-03` — Rename, edit and delete collections from the web
- #149 `p04-memory-review-2026-09-02` — Review harvested knowledge faster and tune what gets proposed
- #161 `2026-09-23-analyst-sessions-improved` — Review analyst sessions by outcome, cost and content
- #169 `2026-09-16-access-picture-in-chat-new` — Admins can ask the chat who has access to which data
- #170 `2026-09-16-privacy-link-new` — A Privacy link on every page and on the sign-in page
- #186 `2026-09-23-prompts-in-git-new` — Keep agent instructions in Git and review them like code
- #189 `2026-09-16-snowflake-key-pair-changed` — New Snowflake connections use key-pair sign-in by default
- #191 `2026-09-16-package-tables-improved` — Put tables in a data package in one step, shared only when you decide
- #197 `2026-09-17-collection-source-improved` — Collections show which connected system they mirror
- #199 `2026-09-16-memory-follow-ups-new` — Company knowledge can suggest the next step after an answer
- #204 `2026-09-16-app-sharing-improved` — Share a data app from its page, the CLI or chat
- #205 `2026-09-23-app-data-packages-new` — Data apps name their data, and you can take it into your own AI
- #211 `2026-09-16-marketplace-hosts-improved` — Private plugin marketplaces can live on Bitbucket or GitLab
- #218 `2026-09-16-navigation-options-new` — Admins can choose a top navigation bar and extra Library shortcuts
- #220 `2026-09-16-onboarding-switch-new` — Admins can turn off the guided onboarding for everyone
- #244 `2026-10-01-library-connections` — The Library shows which external systems your agents can reach
- #246 `2026-10-01-admin-restart` — Admins restart Agnes services from the browser
- #288 `2026-10-08-session-telemetry` — Claude Code and Codex sessions arrive by telemetry
- #290 `2026-10-08-sandbox-no-admin` — An admin's chat agent no longer acts with admin rights
- #291 `2026-10-08-final-keeps-comments` — Marking an artifact Final no longer closes comments
- #301 `2026-10-08-agent-run-cancel` — Cancel a running agent run
- #304 `2026-10-08-sharepoint-folder-reindex` — Refresh one SharePoint folder yourself
- #323 `2026-10-08-mcp-source-health` — Admins see whether each MCP source works, and agents say which one broke
- #326 `2026-10-08-desktop-telemetry` — Usage from Claude Code in the desktop app is now recorded

**Operator or infrastructure only (environment variables, deployment, branding); belongs in the technical changelog**

- #13 `2026-08-05-chat-self-hosted-sandbox` — Run chat on your own servers without a cloud sandbox account
- #35 `2026-08-06-domain-move` — Moving Agnes to a new address no longer breaks links and the CLI
- #36 `2026-08-15-no-server-freezes` — One slow download or deploy no longer freezes Agnes for everyone
- #102 `2026-08-25-postgres-default` — New installations store their settings in Postgres
- #103 `2026-08-18-branding` — Your brand name and icon everywhere in the web app
- #153 `p10-llm-telemetry-export-2026-09-04` — Send every AI call to your own monitoring
- #154 `platform-server-config-applies-2026-09-02` — Server settings take effect everywhere right after saving
- #166 `2026-09-16-config-secret-references-changed` — Server settings can no longer read arbitrary server secrets
- #167 `2026-09-19-credential-endpoint-controls-changed` — Server keys can only be sent to AI endpoints the operator approved
- #214 `2026-09-16-mcp-domain-move-improved` — Connected AI tools keep working after your instance moves domain
- #219 `2026-09-16-delivery-channels-new` — Operators choose how often an instance upgrades: every change or daily
- #269 `2026-10-06-otlp-env-removed` — Trace export is configured only in the server configuration
- #295 `2026-10-08-performance` — Library, queries and restarts no longer slow everyone down

**Developer, API or CLI detail**

- #83 `2026-08-18-first-pull` — Your first data pull skips the largest tables
- #84 `2026-08-17-mcp-tool-hints` — Your AI tools can tell which Agnes tools only read
- #127 `p08-mcp-source-oauth-2026-09-03` — Connect MCP servers with stricter sign-in rules
- #129 `p07-app-fetch-2026-09-01` — Let an agent read a data app without handing it a password
- #130 `p07-deploy-exposure-check-2026-09-02` — Publishing a data app warns about exposed files
- #157 `2026-09-19-report-a-problem-removed` — Reports no longer ask you to pick a kind
- #184 `2026-09-19-agent-api-human-input-new` — Programs talking to an agent can pass its questions to a person
- #193 `2026-09-19-sync-watch-new` — Get told in the terminal when a table finishes syncing
- #262 `2026-10-06-cli-profiles` — One CLI for several Agnes instances
- #266 `2026-10-06-agent-builder-connections` — Give an agent connected systems right in the builder
- #280 `2026-10-08-agent-cli` — Create, update and run agents in the background from the terminal
- #281 `2026-10-08-agent-notebook-edit` — Write and edit notes in an agent's notebook
- #309 `2026-10-08-artifact-read-all` — Read a whole artifact in one CLI command

**Artifacts and Wallet sub-features below the bar (the parent launch card covers them)**

- #227 `2026-10-01-artifacts-decisions-links` — Record decisions on an artifact and see how documents connect
- #252 `2026-10-06-wallet-purchased-access` — Agents can buy prepaid access to a service and share it
- #256 `2026-10-06-content-systems` — Document types and writing styles for artifacts
- #257 `2026-10-06-artifact-forms` — Readers can send answers from a form inside an artifact
- #287 `2026-10-08-wallet-my-purchases` — See what you have bought and edit a spending mandate
- #310 `2026-10-09-shared-spending-budget` — Share an agent's spending budget with people and groups
- #311 `2026-10-08-payment-window` — Longer payment window, with safety checks before every payment is sent
- #312 `2026-10-08-balance-shortfall-alarm` — Alarm when the wallet holds less money than Agnes accounts for
- #313 `2026-10-08-limits-count-outstanding` — Wallet limits count every unresolved purchase
- #314 `2026-10-08-catalog-status` — Know when the paid-services catalog is out of date

**No user outcome yet, or no business impact**

- #125 `p10-posthog-removed-2026-09-02` — The optional PostHog integration is removed
- #297 `2026-10-08-instruction-artifact` — Let an artifact be an agent's instructions
- #305 `2026-10-08-memory-review-queue` — Review and approve company memory before agents rely on it

## Re-dated

- `2026-10-06-agent-files`: 2026-10-07 (main_merge) → 2026-10-06 (release_date)
- `2026-09-04-keboola-sync`: the 19 Aug AWS/Azure slice-export fix (#46) is folded in and now carries the 4 Sep date of the last piece.
- Why #303: it takes the 1.5.0 release date of its first released piece (#267).

## Re-badged (status)

- `2026-08-12-chat-charts`: Available → Admin turns on
- `2026-08-12-answer-sources`: Available → Admin turns on
- `2026-08-04-chat-approvals`: Available → Admin turns on
- `2026-08-12-project-chat-tools`: Available → Admin turns on
- `2026-08-26-chat-engine`: Available → Admin turns on
- `2026-08-26-app-isolation`: Available → Admin turns on
- `2026-09-01-chat-spend-caps`: Available → Admin turns on
- `2026-09-19-terminal-conversations`: Available → Admin turns on
- `2026-10-06-session-transcripts`: Admin turns on → Available
- `2026-10-08-agent-voice-calls`: Admin turns on → Experimental
- `2026-10-08-tool-secrets-masked`: Available → Admin turns on
- `2026-10-08-chat-sandbox-key`: Available → Admin turns on

## Other changes

**feature_key unified or renamed**

- #4: `p02.databricks-connector` → `p02.databricks`
- #5: `p03.semantic-layer-sources` → `p03.definition-sources`
- #10: `p01.checked-sources` → `p01.answer-sources`
- #16: `p02.connect-account-oauth` → `p08.my-connections`
- #55: `p03.semantic-browse` → `p03.definitions-page`
- #69: `p05.shared-agents` → `p05.agent-sharing`
- #73: `p05.conversational-builder` → `p05.agent-builder`
- #80: `p08.mcp-write-tools` → `p08.mcp-sources`
- #93: `p10.access-policy-builder` → `p10.table-access-policies`
- #104: `p01.paste-into-chat` → `p01.chat-attachments`
- #115: `p10.access-policy-masks` → `p10.table-access-policies`
- #119: `p10.access-policy-hardening` → `p10.table-access-policies`
- #122: `p10.usage-cost` → `p10.ai-cost`
- #133: `p02.keboola-sync-fixes` → `p02.keboola-sync`
- #139: `p04.sharepoint-built-in-pipeline` → `p04.sharepoint`
- #188: `p02.keboola-changed-only` → `p02.keboola-refresh`
- #212: `platform.library-cli` → `p09.library-cli`
- #232: `p05.execution-profiles` → `p05.unattended-runs`
- #247: `p10.issue-reports` → `p10.report-a-problem`
- #263: `p10.okta-groups` → `p10.okta`
- #264: `p10.transcript-retention` → `p10.session-transcripts`
- #271: `p09.mcp-url-policy` → `p08.mcp-sources`
- #273: `p10.usage-accuracy` → `p10.ai-cost`
- #276: `p09.mcp-catalog` → `p08.mcp-catalog`
- #298: `p05.owner-agent-sharing` → `p05.agent-sharing`
- #303: `p05.agent-output-files` → `p05.agent-files`
- #321: `p01.tool-secrets-masked` → `p10.tool-secrets-masked`
- #327: `platform.kai-e2b-key-in-vault` → `p01.chat-sandbox-key`

**kind changed**

- `2026-08-12-build-from-chat`: fixed → new
- `2026-09-04-table-access-policies`: new → improved
- `2026-09-16-document-search`: fixed → improved
- `2026-10-06-agent-files`: fixed → improved

**link changed**

- `2026-08-15-new-layout`: p00-front#can-do → p01-ask-agnes#looks
- `2026-08-15-definition-sources`: p03-trusted-numbers#build → p03-trusted-numbers#can-do
- `2026-08-12-answer-sources`: p01-ask-agnes#how → p01-ask-agnes#can-do
- `2026-08-04-my-connections`: p02-trusted-data#can-do → p08-skills-and-plugins#can-do
- `2026-08-06-one-builder`: p08-skills-and-plugins#build → p08-skills-and-plugins#can-do
- `2026-08-26-chat-engine`: p01-ask-agnes#how → p01-ask-agnes#controls
- `2026-08-19-mcp-sources`: p08-skills-and-plugins#controls → p08-skills-and-plugins#can-do
- `2026-09-19-terminal-conversations`: p01-ask-agnes#build → p01-ask-agnes#can-do
- `2026-10-01-user-documentation`: t-technical-deep-dive#more → p01-ask-agnes#can-do
- `2026-10-06-mcp-sources`: p09-your-tools#controls → p08-skills-and-plugins#controls
- `2026-10-08-mcp-catalog`: p09-your-tools#can-do → p08-skills-and-plugins#can-do
- `2026-10-08-notifications`: t-technical-deep-dive#more → p10-governance#can-do
- `2026-10-08-navigation`: t-technical-deep-dive#more → p01-ask-agnes#looks
- `2026-10-08-mobile`: t-technical-deep-dive#more → p01-ask-agnes#looks
- `2026-10-08-agent-voice-calls`: p05-agents#can-do → p01-ask-agnes#can-do
- `2026-10-08-tool-secrets-masked`: p01-ask-agnes#controls → p10-governance#controls
- `2026-10-08-chat-sandbox-key`: t-technical-deep-dive → p01-ask-agnes#controls

**Retitled or rewritten** (merged content, or wording that overpromised)

- `2026-08-15-databricks`
- `2026-08-15-definition-sources`
- `2026-08-12-chat-charts`
- `2026-08-12-answer-sources`
- `2026-08-04-chat-approvals`
- `2026-08-14-simulate-a-person`
- `2026-08-12-build-from-chat`
- `2026-08-06-publisher-trust`
- `2026-08-14-jira-data`
- `2026-08-27-chat-files`
- `2026-08-20-library`
- `2026-08-18-definitions-page`
- `2026-08-25-propose-definition`
- `2026-08-28-fact-graph`
- `2026-08-31-sharepoint-permissions`
- `2026-08-30-agent-builder`
- `2026-08-19-mcp-sources`
- `2026-08-17-microsoft-signin`
- `2026-09-01-chat-attachments`
- `2026-09-04-table-access-policies`
- `2026-09-01-ai-cost`
- `2026-09-04-keboola-sync`
- `2026-09-01-definitions-in-workspace`
- `2026-09-16-report-a-problem`
- `2026-09-16-session-analysis`
- `2026-09-16-conversation-export`
- `2026-09-23-metrics-for-chat-agent`
- `2026-09-16-document-search`
- `2026-10-01-artifacts`
- `2026-10-01-unattended-runs`
- `2026-10-01-user-documentation`
- `2026-10-06-agent-wallet`
- `2026-10-06-chat-memory`
- `2026-10-06-okta`
- `2026-10-06-session-transcripts`
- `2026-10-08-navigation`
- `2026-10-08-mobile`
- `2026-10-06-agent-sharing`
- `2026-10-06-agent-files`
- `2026-10-08-chat-sandbox-key`

## Removed or reverted inside the window

- Report a problem launched 16 Sep and was switched off by default on 1 Oct: the launch card is badged Admin turns on and the 1 Oct change card stays (`2026-10-01-report-a-problem`).
- Keboola's instance-wide skip-unchanged setting (23 Sep) was replaced by a per-table choice on 1 Oct: both cards stay; the 23 Sep card does not mention the gone setting.
- Top navigation bar and extra rail rows (16 Sep) remain opt-in admin options; dropped as a niche knob, and the 8 Oct navigation card describes the default.
- Corporate memory v2 review queue (#305): nothing is delivered to agents from the new store yet, so the card would promise an outcome that does not exist; dropped.
- Stack auto-membership flipped on/off/on between 6 and 15 Aug; one card dated 15 Aug. `switches.py` keeps the literal default false, but its description and the redesign preset make it the default.

## Doubts

- Agents page says Available with "requires web chat"; here agent cards are Available, while chatting with an agent (#38) is Admin turns on. Align the product page or the timeline if one convention is preferred.
- #305 corporate memory review queue was dropped as "no outcome yet"; restore it when the store starts delivering to agents.
- Organization verification (#25, merged into publisher trust) is behind `store.verification_enabled`, not in `app/switches.py`.
- #86 Microsoft sign-in is set by the operator; Okta (#289) is set in Server configuration. Both badged Admin turns on.
- #42 Snowflake and #4 Databricks are Available with an admin-connect requirement, matching the data-source convention on p02.
- 14-day window (26 Sep – 9 Oct) still holds 39 cards because it spans three releases with the Artifacts and Wallet launches.

## Revision after Astra review (2026-10-09)

Source: `../research/astra-news-review-1.md`, sections 1-6. Re-checked against `origin/main` `7191f4b141` (2026-10-09); the two fragments added since `d3c08cbc1e` are included (Slack lease fix as a new entry, the switchboard prompt as a source of the voice-calls entry).

Counts: 139 → 160 entries; major 23 → 24; action needed 24 → 28; 19 entries now `audience: admin` (18 of them action needed).

**Dating.** Every merged clause that arrived later is now dated in the summary ("Since 28 Aug …") or split out: build-from-chat, Snowflake, chat files, fact graph, SharePoint, agent builder, AI cost, webhook triggers, chat approvals, chat charts, Jira, simulate a person, definition sources, Definitions page, MCP sources, audit retention, SharePoint permissions, chat attachments, session analysis, chat memory, agent files, agent sharing (6 Oct), policied pull. `2026-08-12-chat-charts` became `2026-08-10-chat-charts` (charts shipped 10 Aug).

**Split out** (new entries): `2026-09-01-chat-file-preview`, `2026-09-02-fact-extraction` (major), `2026-08-30-agent-preview` (needs chat), `2026-09-16-ai-cost-breakdown` (major; the 1 Sep card is now normal).

**Added** (were missing or dropped): `2026-10-01-macos-chat` (Experimental: built from source with Xcode, no signed download), `2026-10-01-schedules-tab`, `2026-10-06-artifact-forms`, `2026-10-06-document-types`, `2026-10-06-design-system-kept` (action), `2026-10-06-system-theme`, `2026-10-08-agent-run-cancel`, `2026-10-09-shared-spending-budget`, `2026-10-08-instruction-artifact`, `2026-10-08-corporate-memory-cutover` (action; states that the new store does not feed agents yet), `2026-10-08-admin-chat-no-admin-rights`, `2026-09-16-snowflake-key-pair` (admin), `2026-10-01-graph-renamed` (admin, action), `2026-09-16-builder-chips-removed`, `2026-10-08-jira-sla-correct`, `2026-10-09-stale-document-text`, `2026-10-09-slack-after-restart`. This restores dropped drafts #189, #230, #256, #257, #290, #297, #301, #310, #316 and the stale-text half of #306, and supersedes the #305 drop.

**Authority and privacy wording.** Shared agents: owner's access limited to what the owner attached, row policies bound to the caller, per-connection sign-in choice (own sign-in by default, My account or Nobody else since 8 Oct). Slack channel: gated members, owner's identity. Transcripts: upload on by default, also for older workspaces; automatic upload at session end, manual push still possible; kept forever unless an admin sets retention. Tool-secret masking: header values in displayed and copied content only. SharePoint anonymization: the producer's declaration, not verified by Agnes. Session analysis: only the extracted summaries leave out personal data. Group sync: request-triggered refresh after 15 minutes, Postgres only. The absolute guarantees Astra flagged ("any tool that changes something", "every AI call is priced", "Jira data is complete", "only documents they could open", "uploads happen only at session end", "within 15 minutes", "agents use your metrics") are gone.

**Prerequisites.** Postgres added to webhook triggers (plus secrets vault), MCP catalog group enablement, notifications, group sync, AI cost breakdown, agent sharing (6 Oct). Fact extraction names both switches. Voice calls: per-agent enablement, verified phone numbers, telephony only for phone. Codex: restart and one-time `/hooks` review. Chat sandbox key narrowed to the built-in engine with cloud sandboxes, Postgres, and the apply step. BigQuery passthrough gains an action for local copies and the refused shared contexts.

**Audience.** New optional field `audience` (`everyone` default, `admin`). Admin: Astra's seven technical actions plus chat engine, app isolation, hidden admin pages, magic link, usage data access, plugin availability, audit retention, unsafe MCP addresses, data-app authoring, Report a problem default, Snowflake key pair, graph rename. The reader hides them until "Include admin and technical changes" is on (`adm=1`) and says how many admin actions are hidden.

**Provenance.** The five invented fragment paths are restored to their real `teag-…` names. Ticket-prefixed names in `source_refs` are accepted; reader fields stay free of ticket ids (the build rejects them).

**Business wording and Czech.** Rewritten per Astra §4: grant tier, policied pull, validate query, MCP catalog, AI cost, metrics title; Czech for AI cost, metrics, live data, wallet, notifications.

**Rejected.** Removing the deployment hostname from product links (Astra §5, first bullet): the pages are deliberately published on one instance, so links stay absolute. Astra's "1.0.0 Removed" for builder chips is correct only in part: the removal bullet sits in 1.0.0 Removed and the cross-builder behaviour in 1.0.0 Changed; both are cited.
