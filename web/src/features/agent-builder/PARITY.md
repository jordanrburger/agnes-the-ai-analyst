# /agents/build feature parity: Jinja → React

This checklist is the source of truth for flipping `/agents/build` to React (TEAG-1030). It applies
decision D10 (`.claude/rules/frontend-decisions.md`: a migration drops no control the Jinja page has)
and D11 (`BuilderShell` for every builder), and is tracked in keboola/agnes-the-ai-analyst#3132. The
flip is gated on every row being ticked. Each row names a user-visible control, state or message and
where the Jinja head implements it (`agents.html` function or element id, or one of its modules in
`app/web/static/js/`). Tick `[x]` when the React head covers the row. Tick a deliberate difference
too, and add "(decided: …)" with the reason. Rows about the agents _list_ are out of scope: in
`builder_only` mode the list view is hidden and `/agents` is already React.

The port lands staged (`spa: false`, D27) in the slices below, one PR each, then one flip PR that
deletes the template.

## Slice 1 — route, shell, header, identity, save and leave

### Route, server handler and page shell

#### Route and redirects

- [x] `/agents/build` served by `agents_page` (GET, signed-in user via `get_current_user`) — `app/web/router.py` `agents_page`
- [x] Agent profiles off (`get_agent_profiles_enabled()` false): new look shows the 404 "feature off" page for guard `agent_profiles` (with an "ask" support link), otherwise 302 redirect to `/` (React: the route's `agent_profiles` guard) — `agents_page`, `_feature_off_page`
- [x] `?open=<id>` naming the default agent redirects 307 to `/chat` (the default agent has no builder) (React: the `agent_builder` redirect in `app/web/spa.py`, plus a client redirect) — `agents_page`, `_is_default_agent`
- [x] `/agents/templates` and `/agents/templates/{id}` redirect 307 to `/agents?view=templates[&tpl=<id>]`, carrying other query params except `view`/`tpl`/`open` — `agent_templates_address`
- [x] `/agents/{agent_id}` redirects 307 to `/agents?open=<id>`, carrying other query params — `agent_address`
- [x] `builder_only` is true only when the path is exactly `/agents/build` (decided: the React route is only the builder) — `agents_page` (`builder_only=request.url.path == "/agents/build"`)

#### Page shell

- [x] Browser title "Agents — {instance}" — `agents.html` `block title`
- [x] Wide container (`container--wide`) — `block container_modifier` (decided: D49 one page width; BuilderShell is full-bleed)
- [x] Agents/Schedules tab strip (`agent_tabs.head(active_tab, agent_attention_count)`, active tab "agents") rendered but hidden in builder-only mode — `block page_head`, `.idx-head { display: none }` under `{% if builder_only %}` (decided: the tab strip is hidden in builder-only mode; the React route has no list head)
- [x] Builder-only mode hides the list head, list notices and list view (`.idx-head, #ag-list-notice, #ag-list-view { display: none }`) (decided: the React route has no list) — `agents.html` `<style>` `{% if builder_only %}`
- [x] Builder view mounts in `#ag-builder-view` (starts `hidden`); list view `#ag-list-view` empty container — `block page_surface` (decided: Jinja mount points; the React route renders the shell itself)
- [x] Hidden file input for the builder conversation's paperclip lives outside the view so a re-render never drops an open picker — `#ag-chat-file-input` (decided: React `pickFile` makes the input on demand and a re-render cannot drop it; `ab/BuildPane.tsx:344-348`)
- [x] Opening a builder in builder-only mode collapses the app rail (`data-rail-hold="collapsed"` on `<html>`); closing removes it — `openBuilder`, `closeBuilder`
- [x] Body class `ag-building` toggled while the builder is shown (drives full-bleed white surface, header padding) — `setPageHead` (decided: a body class drove the Jinja full-bleed; the BuilderShell pattern owns its surface)
- [x] Page head band, page notice and `.idx-head` band hidden together while building — `setPageHead`, `pageHeadBand` (decided: the React route has no list head band to hide)
- [x] Phone width (≤600px): builder header actions wrap to a full row, status pill pushed left, "unsaved" marker and share chip hidden, buttons don't wrap text — `<style>` `@media (max-width: 600px)` `#ag-builder-view .ag-build-actions` (decided: header wrapping at phone width is the PageHeader pattern's job; `pat/PageHeader.tsx`)
- [x] Phone width: recipient "About" view header stacks (title row full width, actions right) and reach rows go single column — `@media (max-width: 600px)` `.ag-abt-*` (decided: the About view is a `DetailPage`, and that archetype handles the narrow layout)
- [x] Builder's own notice copy (`.pnote`) sits after the columns with 18px top margin — `#ag-builder-view .pnote` (decided: agents.html styles `.pnote` but its builder JS never renders one, so nothing visible is lost)
- [x] Agent panel island mounted (sheet placement) when `can_agent_panel` — `block scripts` `data-agnes-island="agent-panel"` (decided: no island; the builder renders the same panel body as a sheet from its ⋯ menu, gated by the page context's `switches.agent_panel`)
- [x] Share dialog island mounted — `spa_island_tags('src/islands/share-dialog/main.tsx')`
- [x] Voice call assets loaded (`voice_call.css`, `voice_call.js`) — `block head_extra`

#### Page-level notices (server-rendered, list slot — hidden on /agents/build)

- [x] "1 schedule needs you" / "{n} schedules need you", body "A scheduled run failed or asked a question while nobody was watching. See what happened, fix it or dismiss it on the Schedules tab.", label "Schedules that need you", CTA "Review" → `/agents/schedules?show=attention` — `#ag-attention-notice` (inside hidden `#ag-list-notice`) (decided: list-only notice, hidden on /agents/build)
- [x] Chat on but caller lacks chat access: "You can build agents here, but you cannot chat with them yet" / "Web chat is switched on per group by an admin, and none of your groups has it — the Chat button on each card will answer “no access” until one does. Ask an admin to add you to a group that has chat.", label "Chat access" — `#ag-list-notice`, `can_chat_here` (decided: list-only notice; the recipient About view shows the same advice per agent, `ab/aboutModel.ts` `stateCallouts`)
- [x] Chat off: "Web chat is off on this instance" / "Nobody can talk to agents here until an admin turns it on.", label "Chat access" — `#ag-list-notice`, `chat_enabled` (decided: list-only notice; About shows "Web chat is off on this instance", `ab/aboutModel.ts` `stateCallouts`)

### Server-rendered context and data islands

#### Viewer and permissions

- [x] Viewer island `{is_admin, chat_enabled, can_chat, builder_only}` (React: `GET /api/v1/agent-builder/page-context` `viewer`) — `#ag-viewer`, `VIEWER`, `IS_ADMIN`, `CHAT_ENABLED`, `CAN_CHAT`, `BUILDER_ONLY`
- [x] `chat_enabled` = chat is available on this deployment (role-split gateway aware) — `agents_page`, `chat_is_available(request.app)`
- [x] `can_chat_here` = chat enabled AND `can_access(user, CHAT, "chat")` (same predicate the runtime 403s `chat_access_denied` on) — `agents_page`
- [x] Can chat with an agent only when it has a slug and chat is enabled and the viewer can chat — `canChatWith`
- [x] Call button only when agent has slug, viewer can chat, `a.voice_enabled`, and `AgnesVoiceCall.available()`; label "Call {name}" — `callButtonHtml` (decided: `callButtonHtml` is rendered only on list cards, `agents.html:1437,1443`, never in the builder)

#### Data islands

- [x] Knowledge pool: RBAC-scoped data packages, memory domains and file collections the caller can reach (React: page-context `knowledge`) — `#ag-knowledge-data`, `KNOWLEDGE`, `knowledge_sources_for(user)`
- [x] Names of knowledge attached to the caller's own agents that the caller can no longer reach (id → name, looked up in data packages, memory domains, file corpora) (React: page-context `attached_names`) — `#ag-attached-names`, `ATTACHED_NAMES`, `_attached_knowledge_names`
- [x] Template prefill `{id, fields}` or `{id, error}` from `?template=<id>` (React: page-context `template_prefill`) — `#ag-template-prefill`, `_agent_template_prefill`
- [x] Template prefill error reasons: "it is not available to you." (`template_not_found` / `entity_not_found`), "it has no instructions yet." (`template_has_no_content`), "it could not be read." (other) — `_agent_template_prefill`
- [x] Template prefill fields: name, instructions, role (falls back to description), tone, greeting, knowledge (offered package ids), `suggested_schedule`, `data_gaps`; built-in templates via `builtin:` prefix; store visibility enforced — `app/api/agents_builder_shared.py` `_template_prefill`
- [x] Attention per agent `{agent_id: count}` (React: page-context `attention_by_agent`) — `#ag-attention-data`, `ATTENTION_BY_AGENT`, `attention_by_agent`
- [x] Autonomy config `{inbound_triggers_enabled, tools_runtime}` (only place an owner learns the public fire URL is off) (React: page-context `switches`) — `#ag-autonomy-config`, `get_agent_inbound_triggers_enabled`, `tools_runtime_available`
- [x] Wallet spending `{available, allowance:{daily_usd, monthly_usd, frozen, spent_today_usd, spent_month_usd}}` (omitted when `wallet` switch off; `available:false` without Postgres) (React: page-context `wallet`) — `#ag-wallet-data`, `_wallet_spending`
- [x] Daily spend limit `{daily_cap_usd, spent_today_usd, limit_reached, as_of}` from the running chat config (`0` = off; `spent_today_usd` null when unreadable) (React: page-context `daily_limit`) — `#ag-limits-data`, `LIMITS`, `_daily_spend_limit`
- [x] Action config `{report_actions}` (React: page-context `switches.report_actions`) — `#ag-action-config`
- [x] Standing instructions on marker (React: page-context `switches`) — `#ag-standing-config`, `STANDING_ON`
- [x] Instruction history on marker (React: page-context `switches`) — `#ag-instruction-history-config`
- [x] Artifact reach on marker (React: page-context `switches`) — `#ag-artifact-reach-config`, `ARTIFACT_REACH_ON`
- [x] Voice config `{available, ready, worklet_url}` (React: page-context `voice`; the worklet URL is the SPA's own asset) — `#ag-voice-config`, `_voice_page_state`

### State, dirty tracking and save

#### Working copy and dirty state

- [x] New agent defaults: empty name/role/instructions, tone "concise", greeting "Hi! How can I help?", no knowledge/plugins/connections, surfaces web only, status "draft", empty sign-in modes — `makeAgent`, `STOCK_GREETING`
- [x] Unsaved = editable fields (name, role, instructions, tone, greeting, knowledge, plugins, connections, surfaces, status, sign_in_modes) differ from the baseline taken on open and after each save — `EDITABLE`, `snapshot`, `setBaseline`, `isDirty`
- [x] Section work (autonomy, action policy, voice pending edits) also counts as unsaved for existing agents — `sectionWork`, `hasUnsaved`
- [x] Pending work = creating in flight, unsaved changes, or (new agent) composer has a file or a draft other than the prefilled one — `hasPendingWork`, `composerHasWork`
- [x] Every edit updates `updated`, syncs header Save/unsaved marker, the stale mirror, and withdraws a turn card's proposal/undo about the changed field — `touch`
- [x] Instruction history restore: applies the restored text only if instructions weren't touched since, and moves the baseline's instructions to it — `historyHooks.onRestored`

#### Save (existing agent)

- [x] Save sends `PUT /api/v1/agents/{id}` with builder fields; blank name is omitted; git-bound prompt (`prompt_binding`) omits instructions — `saveAgent`, `agentPayload`
- [x] Edits typed during an in-flight PUT stay unsaved (baseline = what was sent) — `saveAgent` `sentSnap`
- [x] Response picks up re-derived slug and fresh card (keeps prior sharing if the response lacks it); dispatches `agnes:agent-looks-stale` — `saveAgent`
- [x] After save: toolset re-checked, action-policy tools reloaded — `saveAgent`
- [x] Toast "Saved." or, when shared, "Saved. Everyone it's shared with sees the change right away." — `savedToast`
- [x] Error toast "Could not save: {message}" — `saveAgent`
- [x] Error text: `scope_item_not_accessible` → "You don’t have access to {name} yourself, so you can’t add it to this agent. Ask an admin to give you access, or to add it for you."; else server `detail.message`/`detail` string; else "HTTP {status}" — `saveErrorText`, `refusedItemName`
- [x] Save all: agent PUT first, then each section's commit (autonomy, action policy, voice) in order — `saveAll`
- [x] Partial failure: failed sections expand, "More" opens, first failed section scrolls into view; toast "Saved everything except {sections}. The section shows why." or "{sections} wasn’t saved. The section shows why." — `saveAll`
- [x] Section commit exception toast "Could not save. Try again." — `saveAll`
- [x] `saving` flag disables/relabels header Save while in flight — `saving`, `syncHeaderState`

#### Create (new agent)

- [x] First save of a new agent `POST /api/v1/agents`; blank name sent as "Untitled"; carries `template_entity_id` when from a template — `createOnServer`
- [x] Concurrent create calls share one request — `createOnServer` `creating`
- [x] Toast "Saved and marked ready." (status ready) or "Saved as a draft." — `createOnServer`
- [x] Create failure toast "Could not save: {message}" that does not auto-dismiss (`timeout: 0`) — `createOnServer`
- [x] On create: adopt server fields, URL replaced with `?open=<new id>`, "More" open state kept, autonomy/spending/voice sections open, standing instructions section added after first save — `adoptCreated`, `replaceBuilderUrl`, `addStandingSectionAfterFirstSave`
- [x] Agent created from a template creates its suggested schedule, then schedules load — `adoptCreated`, `createTemplateSchedule`

#### Edit permission

- [x] May edit when not shared, or shared with `card.management.edit.available` (React: the index row's `editable`) — `mayEdit`
- [x] Recipient = not mine and may not edit; opens read-only "About" view (sections closed, reach and standing instructions loaded, no baseline) — `isRecipient`, `openBuilder`
- [x] Missing card treated as an unowned draft (no crash) — `cardOf`

### Header status, ownership and sharing

#### Status pill

- [x] "Unavailable" (paused: shared agent whose owner is deactivated) (React: `agentStatus` from the agents index) — `isPaused`, `statusPill`
- [x] "Ready" / "Draft" from `card.status` — `statusPill`
- [x] Run status overrides header pill: "Needs you" / "{n} need you", "Failed", "Running too long", "Running" (from `GET /api/v1/agents/index`); not for paused agents — `loadRunStatus`, `runStatusWords`, `headerStatusPill`

#### Ownership lines

- [x] "Owned by {owner}" / "Shared with you" with tooltip "Shared with you — only the owner can edit or delete it" — `ownedByHtml`
- [x] Owner label adds " (deactivated)" — `ownerLabel`
- [x] Owner first name fallback "the owner" — `ownerFirstName`
- [x] Via text: "via {group}", "via {A} and {B}", "via {A} +{n}", or "shared with everyone" — `viaGroupsText`, `viaCardText` (decided: `viaCardText` is card meta on the list; the About view uses its own via line, `ab/aboutModel.ts:83-111`)
- [x] Recipient meta: owner (tooltip "Shared with you — only the owner can change it") · via; fallback "Shared with you" — `sharedMetaHtml` (decided: `sharedMetaHtml` is list card meta only, through `metaLineHtml`)
- [x] "Default agent" meta with tooltip "Every chat is attributed to this agent" — `metaLineHtml` (decided: list card meta only; the default agent redirects to /chat, D39)

#### Sharing state

- [x] Sharing summary: "Shared with everyone" / "Shared with {group}" / "Shared with {n} groups"; "{group|n groups} waiting for approval"; "{group|n groups} declined" — `sharingSummary`
- [x] Sharing tooltip: "{shared}." or "Only you can use it." + "Waiting for approval: …." + "Declined: …. Open Share to see why." — `sharingTip`
- [x] Share chips: "Everyone" / group / "{n} groups"; "{x}: declined by an admin" (stopped mark); "{x}: waiting for approval" (draft mark); "Not shared" — `sharingChips`, `sharingChipHtml` (React: `sharingChips`, declined and waiting chips as `StatusMark` stopped/draft)
- [x] Share opens the shared Share dialog (resource "agent", title = agent name, `approvalRequired`, `draft` when not ready, `isAdmin`); on save or declines seen, re-reads sharing via `GET /api/v1/agents` — `shareAgent`, `refreshSharing`

### URL, history and leaving

#### URL push/replace

- [x] Opening an agent pushes `?open=<id>` (skipped when already there, from history, or for the local draft) — `pushBuilderUrl`, `openBuilder` (decided: the router URL is the state, so opening is a navigation)
- [x] Created agent replaces the URL with `?open=<id>` — `replaceBuilderUrl`
- [x] Leaving pushes the URL without `open` — `pushListUrl` (decided: Back is a link to `/agents`, so router navigation pushes)
- [x] Leaving after delete replaces the entry (Back never lands on a deleted agent) — `replaceListUrl`, `closeBuilder({replaceUrl})`
- [x] Back/Forward to `?open=<other id>`: opens that agent (a never-saved new agent first asks to discard) — `popstate` handler
- [x] Back to a URL without `open` runs the leave flow; refused → builder re-pushed as a new entry — `popstate` handler

#### Open / close / leave

- [x] Opening a different agent resets the conversation and preview panes (React: the route remounts per `open`) — `openBuilder`, `resetBuilderPanes`
- [x] Local draft placeholder dropped when opening a real agent — `openBuilder`, `LOCAL_DRAFT_ID` (decided: React has no local-draft placeholder row; a new agent is `NEW_AGENT_ID` state)
- [x] Opening flavour: edit / from template (name) / new — `openBuilder` `opening`
- [x] `opts.tab` opens straight on a pane (draft card's Preview) — `openBuilder`, `builderTab` (decided: `?tab=preview` in the URL; creating a new agent keeps it)
- [x] Default collapse: Identity open; Knowledge, Capabilities, Surfaces, Schedules, Boundaries, autonomy, spending, voice, action policy, channels, instruction history, standing all collapsed — `openBuilder` `collapsed`
- [x] `opts.section` opens that section (Identity collapses; non-core section opens "More"), scrolls it into view after load with re-tries at 600ms/1500ms unless the reader scrolled; smooth unless reduced motion — `openBuilder`, `pendingSection`, `CORE_SECTIONS`
- [x] `opts.section === 'identity'` or `opts.focus === 'instructions'` focuses Instructions — `openBuilder`, `focusInstructions`
- [x] `opts.schedule` opens that schedule's edit form; `opts.newSchedule` focuses the add form (after plugins render) — `openBuilder`, `startScheduleEdit`, `focusScheduleForm`
- [x] `opts.tool` focuses a tool in autonomy sections — `openBuilder` `AgentAutonomy.open({focusTool})`
- [x] On open: plugins+connections, schedules, skills, standing, spending, voice, action policy, channels, instruction history load; conversation restored for existing agents; scroll to top — `openBuilder`
- [x] Close resets panes, closes all sections, clears state, removes rail hold, remembers last agent for the list's `open` — `closeBuilder`, `leftAgentId`
- [x] Leave with nothing pending closes immediately; waits for an in-flight create first — `leaveBuilder`
- [x] Leaving a never-saved agent: confirm "Discard this agent?" / "It has not been saved. What you entered will be lost." / "Discard" (danger) / "Keep building" (React: `LeaveGuard` copy) — `leaveBuilder`
- [x] Leaving with unsaved edits: confirm "Leave without saving?" / "Your changes to “{name|this agent}” will be discarded." / "Discard changes" (danger) / "Keep editing"; confirm reverts to baseline (React: `LeaveGuard` copy) — `leaveBuilder`, `revertToBaseline`

#### Builder-only exit to /agents

- [x] In builder-only mode, any return to the list instead navigates (`location.replace`) to `/agents` — `renderList`, `listAddress`
- [x] Exit address keeps `open` + `share=1` when arrived with both, `from_template=1`, else restores the list's last search from `sessionStorage['agnes.agents.listSearch']`; adds `open=<last agent>` — `listAddress`
- [x] A toast shown just before exit is carried to `/agents` via `sessionStorage['agnes.flash.toast']` — `watchBounceToasts`, `renderList`

### Identity

- [x] Role field "Role — one line, for people choosing the agent; the agent never sees it", placeholder "e.g. Answers revenue questions from our governed metrics.", max 90 — `identityBody` `data-ag-field="role"`
- [x] Instructions textarea "Instructions — what it should do, and what it should avoid", placeholder "e.g. Always use canonical metric definitions. Cite the table you queried. Never invent numbers." — `identityBody` `data-ag-field="instructions"`
- [x] Git-bound prompt: label "— managed in the template repository", textarea read-only, hint "Bound to {git_path} in the template repository — edit it there. Ask an admin to unbind it to edit here." — `identityBody`, `a.prompt_binding`
- [x] Tone chips Concise / Friendly / Formal / Playful with `aria-pressed` (React: a design-system `ToggleGroup`) — `identityBody`, `TONES`, `data-ag-tone`
- [x] Greeting "Greeting — its first line; the agent knows it opened with it", placeholder "Hi, I'm …" — `identityBody` `data-ag-field="greeting"`
- [x] Name last: "Name — last, once you know what it is", placeholder "e.g. Revenue Analyst", max 40 — `identityBody` `data-ag-field="name"`
- [x] Note "Instructions replace the default analyst prompt. Agnes still adds its own rules for reading data safely, so write who the agent is and what it does, not those." — `identityBody`
- [x] Display name via shared agent mark label, fallback "Untitled" — `agentName`
- [x] Builder header avatar (32px, default vs named kind, seeded by id; none for local draft) — `buildAvatarHtml`

### Configuration panel layout

#### Section order and numbering

- [x] Core sections in order: Identity (1), Standing instructions (2, when on and not a new agent), Data & resources, Capabilities, Schedules; numbers shift by one when Standing instructions shows — `cfgBodyHtml`
- [x] Identity header summary "{name or 'Unnamed'} · {tone}", sub "Who it is and how it behaves." — `cfgBodyHtml`
- [x] Data & resources header note "what it knows", sub "What this agent is allowed to reach. Outside of this it says it cannot help, rather than guessing.", summary "N source(s)" — `cfgBodyHtml`
- [x] Capabilities header note "what it can do", sub "The tools it can use — plugins, skills and connected systems.", summary "N enabled" (plugins + connections) — `cfgBodyHtml`
- [x] Schedules header note "when it runs on its own", sub "Run this agent unattended on a cadence — each schedule sends its own prompt. Changes here apply right away.", summary from `scheduleSummary` (decided: the sub is the section lede; `BuilderSection` has no note slot) — `cfgBodyHtml`
- [x] "More settings" `<details>` holding address, Surfaces, autonomy sections, spending, voice, action policy, channels, instruction history and Boundaries in that order — `cfgBodyHtml`, `[data-ag-more]`
- [x] New agent note inside More settings: "Triggers, approvals, credentials and run limits are here once you save the draft." — `cfgBodyHtml`, `.ag-more-note`
- [x] Spending section placed after the `execution` autonomy section when `AgentSpending.enabled()`; for a shared agent with no autonomy sections it renders on its own, read-only — `cfgBodyHtml`, `AgentSpending.sectionHtml`
- [x] Section numbers of voice, action policy, channels, instruction history and Boundaries follow the count each preceding module rendered — `cfgBodyHtml` (`voiceNo`, `*.count`)
- [x] More settings open by default for admins on an existing agent, or when a non-web surface is planned or autonomy is customized; the person's own open/closed choice per agent wins — `moreOpen`, `advancedCustomized`, `moreChoice`
- [x] More settings re-opens after a render when it should be open, never closes it — `syncMoreOpen`

#### Address for scripts and the CLI

- [x] Read-only "Address for scripts and the CLI" field showing the slug, hidden for a new agent or without a slug — `addressHtml`
- [x] Hint "Set when you marked it ready." (ready) / "Follows the name until you mark it ready." (draft) — `addressHtml`

### Header actions

#### New agent

- [x] Status pill, "Save draft" ("Saving…" while saving), primary "Mark ready" — `headActionsHtml` (`isNewAgent`)
- [x] No Delete for a new agent — `headActionsHtml`

#### Existing owned agent

- [x] Header status pill, "Unsaved changes" marker (tooltip "Not saved yet") when dirty (React: the header subtitle) — `headActionsHtml`
- [x] Share button, ⋯ menu slot when it has actions — `headActionsHtml`
- [x] "Mark ready" button only while draft — `headActionsHtml` (decided: D22, one secondary action; Mark ready is the secondary action or a menu item, `ab/useAgentBuilderShell.tsx:344-346,373-374`)
- [x] Primary "Save", disabled when clean; tooltip "Save your changes to this agent" or "Nothing to save. Lists like Schedules and Triggers apply each change right away."; "Saving…" while saving — `headActionsHtml`
- [x] Mark ready disabled with reason "Give it a name and say what it does to mark it ready." / "Give it a name to mark it ready." / "Say what it does, in the role or the instructions, to mark it ready." — `readyBlocker`
- [x] Header repaints on every edit without rebuilding the panel — `syncHeaderState`

#### Status toggle

- [x] Mark ready / Back to draft flips status, saves, reverts on failure, re-renders; ignored while saving — `toggleStatus`, `[data-ag-status]`

#### Builder ⋯ menu

- [x] "Save as template…" for the owner's saved, non-default agent — `builderMenuActions`
- [x] "Agent panel" when the agent-panel island is on the page (not new, not default); opens via `agnes:agent-panel-open`, waits up to 3 s, falls back to `/agents?open={id}` — `builderMenuActions`, `openAgentPanel`, `AGENT_PANEL_ON` (decided: opens the panel sheet in place, `AgentPane sheet`; shown when `switches.agent_panel` is on, so no 3 s fallback is needed)
- [x] "Revert to draft" for a ready agent that isn't shared or waiting on a share — `builderMenuActions`
- [x] "Delete" (danger, with confirmation) for any non-default agent — `builderMenuActions`, `deleteAgent`
- [x] Menu trigger labelled with the agent name, wired once the row menu is ready — `wireBuilderMenu`, `chatRowMenu.trigger`

#### Share button

- [x] Shown only to the owner, and only when ready or already shared/pending — `shareButtonHtml`, `isSharedOrWaiting`
- [x] "Share" with icon, sharing chip and tooltip from the sharing summary; aria-label "Share. {chip}. {tip}" — `shareButtonHtml`, `sharingTip`, `sharingChipHtml`

#### Shared agent (recipient)

- [x] Header shows only status pill and owner line, no Save / Mark ready / Delete — `headActionsHtml`, `ownedByHtml`

### Save as template

- [x] Dialog "Save “{name}” as a template" with sub "Colleagues who use it get their own agent with this role and instructions, and choose what it can reach themselves. Data, connections, schedules and sharing aren't copied." — `openSaveTemplate` (decided: the dialog is the shared React `SaveTemplateDialog` already shipped on `/agents`; it lists what is left out instead of the sentence)
- [x] Fields "Template name" (prefilled name, max 100, focused) and "Description what it does and when to use it" (prefilled role, max 500) (React: the agents list's `SaveTemplateDialog`) — `openSaveTemplate`
- [x] Hint "Your unsaved changes are saved first." when dirty; "Only you can use it until you share it from Templates." — `openSaveTemplate`
- [x] Cancel, backdrop click and Escape close it — `openSaveTemplate`
- [x] Client checks "Give the template a name." / "Say what it does and when to use it." (decided: Save template stays disabled until both are filled, as in the agents list) — `submitSaveTemplate`
- [x] "Saving…" while busy; unsaved changes saved first, failure "Your changes could not be saved, so the template wasn't made. Try again." — `submitSaveTemplate`
- [x] Server errors: description too short ("Describe it in a bit more detail: at least N characters, so colleagues know when to use it."), too long, instructions too short, no instructions, name required/too long; fallback "The template could not be saved. Try again in a moment." (React: `saveTemplateProblem`, shared with the agents list) — `SAVE_TPL_ERR`
- [x] Success toast "Saved “{name}” as a template. Only you can use it until you share it from Templates." — `submitSaveTemplate`

### Builder layout

#### Head and workspace

- [x] Head: back "All agents", avatar badge, title (fallback "New agent", id `ag-build-title`), lifecycle actions — `renderBuilder`, `headActionsHtml`
- [x] Two tabs "Build" and "Preview" in the left pane — `renderBuilder`, `BuilderShell.tabs`, `builderTab` — `LeadTabs`
- [x] Right pane "Configuration" / "what this agent is, editable by hand" — `renderBuilder`, `cfgBodyHtml`
- [x] Full rebuild keeps the configuration column's scroll and the focus — `BuilderShell.keepCfgScroll`, `BuilderShell.keepFocus` (decided: React keeps scroll and focus natively; no full rebuild)
- [x] After render: skill dropdown sync, touched-field flash, conversation scrolled to end, picker, header menu wired — `renderBuilder` (decided: React effects: `flashFields` `ab/useBuildConversation.ts:121`, scroll `ab/BuildPane.tsx:103`, menu is a component)
- [x] No agent: falls back to the list — `renderBuilder`
- [x] Tab switch carries the half-typed composer text across — click `[data-ag-tab]` (decided: both panes stay mounted, each keeps its own draft)
- [x] Section headers toggle collapse in place (no rerender, keeps scroll), `aria-expanded` (React: `BuilderSection`) — click `[data-ag-toggle-sec]`, `collapsed`
- [x] Enter/Space on section headers toggles them (not inside inputs/buttons) (React: `BuilderSection` trigger is a button) — keydown handler
- [x] Header state re-synced after any input/change/click/keydown inside a section — `syncHeaderState` capture listeners (decided: header derives from React state on every render)

#### Pane rendering

- [x] Conversation pane rerenders only the part above the composer during a turn; composer textarea and caret untouched — `renderConvPane`, `paneParts`, `mounted` (decided: React re-renders only what changed; the composer is a controlled component)
- [x] Composer swapped (full pane rebuild) when tab or composer state changes (idle/locked/no-model) — `renderConvPane` (decided: React re-render keyed on state)
- [x] Send/Stop flip in place by busy state — `BuilderShell.setComposerBusy`
- [x] Composer chips refreshed in place (Build tab only) — `renderConvPane`, `createChips`, `BuilderShell.composerChips`
- [x] Paperclip disabled while a turn runs or a file is attached; title "One file at a time" / "Attach a file to the conversation" — `renderConvPane`
- [x] Placeholder: Build uses `createPlaceholder()`, Preview "Ask {name}…" — `renderConvPane`
- [x] Preview composer locked until the agent has a name — `paneParts` (`locked`)
- [x] Configuration pane rerender alone — `renderCfgPane` (decided: React re-renders per component)
- [x] Conversation auto-scrolls to end — `scrollConvToEnd` (`#ag-conv`, `#ag-pv-conv`)
- [x] Fields the last turn wrote flash once — `flagTouchedFields`, `.ag-touched`
- [x] Live mirroring while typing: header title (fallback "New agent"), Identity summary "{name or Unnamed} · {tone}" — `mirrorTitle`
- [x] Preview's unopened greeting follows the Greeting field; stale banner only when it flips — `mirrorGreeting`, `mirrorStale`
- [x] Configuration field input updates the working copy, `updated` time and the unsaved marker — `input` handler `[data-ag-field]`, `touch`

### Save, dirty and leave

#### Leave

- [x] Browser "leave page" prompt when there is pending work (React: `LeaveGuard`) — `beforeunload`, `hasPendingWork`

### URL and deep links

#### Query parameters

- [x] `?open=<id>` opens that agent's builder — `routeFromQuery`
- [x] `&section=<key>` opens with that section expanded; `&focus=prompt`; `&tool=<name>` — `routeFromQuery`
- [x] `&schedule=<id>` / `&new_schedule=1` open Schedules with that edit or the add form — `routeFromQuery`
- [x] `&share=1` (owner only) shows the list with the Share dialog — `routeFromQuery`
- [x] `?new=1` blank draft; `?template=<id>` draft from template; `?from_template=1` list + picker — `routeFromQuery`
- [x] `?from_template=1` with no templates: toast "No agent templates are available to you yet." — `routeFromQuery` (decided: list-side behaviour, owned by React `/agents`, `routes/agents/index.tsx:402-406`, once line 303 forwards the param)
- [x] Unknown `open` id: admin redirected to `/admin/agents#agent-<id>`; others get info toast "That agent isn't shared with you." — `routeFromQuery`, `IS_ADMIN`
- [x] `open` id of another person's agent that is neither yours nor shared with you (admin reaches it, may not change it): admin redirected to `/admin/agents#agent-<id>`; an admin-manageable system agent stays in the builder — `routeFromQuery`, `IS_ADMIN`
- [x] All intent params stripped with `history.replaceState` (one-shot) — `routeFromQuery` (decided: the React URL is the view state; `?open` stays so reloads re-open the same agent, and `new`/`template` are replaced by `?open=<id>` after create)
- [x] No intent → list (on /agents/build reached via the builder-only path's own handling) — `boot`, `routeFromQuery`

### Boot

#### Load

- [x] Agents loaded from `/api/v1/agents`; plugins loaded when any own agent or none — boot fetch
- [x] Load failure toast "Could not load your agents."; list fallback — boot `catch`, `listLoadFailed` (decided: the route has no list to fall back to; BuilderShell `blocked` state with an "All agents" action, `ab/useAgentBuilderShell.tsx:280-295`)
- [x] Render waits for deferred component scripts (`window.agentMark`) — boot `finally` (decided: no deferred scripts in React)
- [x] Builder-only page re-installs the toast watcher (bounce toasts) — `watchBounceToasts` (decided: `flashToast` carries toasts across the exit, `ab/useAgentBuilder.tsx:139,251`)
- [x] Run status loaded — `loadRunStatus`
- [x] Voice call restored after reload — `AgnesVoiceCall.restore`

#### Tour

- [x] First-visit coach-mark "agents" tour, skipped on deep-link arrivals (`open|new|template|from_template`) — `autoLaunchTour('agents')`, `__agnesAgentsDeepLink` (decided: every builder arrival is a deep link (`open`/`new`/`template`), which Jinja already skips; the tour stays on `/agents`)

### Shell — header, workspace, layout (builder_shell.js)

#### Header strip

- [x] Back button "← All agents" leaves the builder for the list (`/agents`) — `BuilderShell.head` (`data-ag-back`, `backLabel: 'All agents'`), `renderBuilder`
- [x] Badge slot between Back and title carries the agent avatar — `BuilderShell.head` `badge`, `buildAvatarHtml`
- [x] Title `<h2 id="ag-build-title">` shows the agent name, falling back to "New agent" (owner) / "Untitled" (recipient) — `BuilderShell.head`, `renderBuilder`, `renderAbout`
- [x] Recipient view: title row holds the name plus a status pill (`titleHtml` replaces the heading block) — `renderAbout`, `.ag-abt-titlerow`, `headerStatusPill`
- [x] Header actions container `#ag-build-actions`, verbs chosen by where the agent is in its life — `BuilderShell.head` `actionsId`, `headActionsHtml` / `aboutActionsHtml`
- [x] Alert region directly under the header, above the workspace (rendered only when `alertsId` given) — `BuilderShell.head` `.ag-alerts` (decided: agents.html never passes `alertsId`, so Jinja renders no alert region)
- [x] A long title ellipsises in its column (`min-width:0; flex:1`) — `BuilderShell.head` (decided: PageHeader wraps a long name, `overflow-wrap:anywhere`, per D31 "two lines at most")

#### Workspace

- [x] Two equal-width panes: conversation left, configuration right (React: `BuilderShell` resizable panes) — `BuilderShell.workspace`, `.ag-work`, `.ag-pane`, `.ag-pane--cfg`
- [x] Configuration header "Configuration" with sub "what this agent is, editable by hand" — `BuilderShell.workspace` (`cfgTitle`, `cfgSub`), `renderBuilder`
- [x] Optional aside line beside the configuration title (`cfgAside`) — `BuilderShell.workspace` (decided: agents.html passes no `cfgAside`)
- [x] Configuration body scrolls on its own (`#ag-cfg-body`) (React: `BuilderShell`) — `BuilderShell.workspace`, `builder.css`
- [x] Full re-render keeps the configuration column's scroll position — `BuilderShell.keepCfgScroll('ag-cfg-body', …)`, `renderBuilder` (decided: React keeps scroll natively)
- [x] Full re-render keeps focus and caret in the composer / field being typed (identity by `data-ag-comp` / `data-ag-field`, or the `.ag-conv` region) — `BuilderShell.keepFocus` (decided: controlled inputs keep focus and caret)
- [x] Below 900px the panes stack, each its own scroll region (pane max-height 70vh, config gets a top border) and the page scrolls again (React: `BuilderShell` stacks below 960px) — `builder.css` `@media (max-width: 900px)` (`.ag-work`, `.ag-pane`, `body.ag-building .idx`)
- [x] Conversation and composer keep a readable 780px measure, centred — `builder.css` `.ag-conv-in`, `.ag-comp-in`
- [x] Picker container `#ag-picker` under the workspace — `renderBuilder`, `renderPicker` (decided: pickers are DialogShell portals, `ab/IngredientPicker.tsx:52`)

#### Build | Preview tabs

- [x] Tab strip "Build" / "Preview" (`role="tablist"`, `aria-selected`) — `BuilderShell.tabs`, `renderBuilder` (decided: the patterns' `Segmented` toggle, a radio group labelled "Conversation")
- [x] Switching tab keeps the other tab's unsent draft — click `[data-ag-tab]` → `paneFor(builderTab).setDraft(live.value)`
- [x] Only the pane below the tab strip re-renders on updates; the composer is not rebuilt mid-turn — `renderConvPane`, `paneParts`, `mounted` (decided: React does not rebuild the composer mid-turn)

#### Configuration sections (shell markup only)

- [x] Numbered collapsible section: number, title, optional note, summary, chevron; header is `role="button"` `tabindex="0"` with `aria-expanded` — `BuilderShell.section`, `data-ag-toggle-sec`
- [x] Enter / Space on a section header toggles it — page `keydown` handler (`[data-ag-toggle-sec]`)
- [x] Optional "+" in a section header ("Add by hand", aria "Add to {title}"), reachable while collapsed — `BuilderShell.section` `addKey`, `data-ag-add`
- [x] Section description leads the body, not the header — `BuilderShell.section` `sub`

#### Picker modal (knowledge / capabilities)

- [x] Modal over the app backdrop, `role="dialog"` `aria-modal`, title + sub, "✕" close (aria "Close") and "Done" — `BuilderShell.picker`, `data-ag-pick-close`
- [x] Fixed height when the pool has more than 8 rows so filtering does not resize the card — `BuilderShell.picker` (`ag-pick--fill`)
- [x] Search box + live "{shown} of {total}" count; count repaints without losing the caret — `BuilderShell.toolbar`, `renderPickerRows`
- [x] Click anywhere on a picker row toggles that row (not when the click hits a real control) — `builder_shell.js` document click listener (`.ag-pick-rows .ag-row`)
- [x] Escape closes the picker — page `keydown` (`closePicker`)
- [x] Knowledge picker uses the shared filter toolbar: search, Filter menu "Filter the pool" with facets "Kind" (multi) and "Already added" (toggle), applied chips, count noun "item", empty "Nothing here matches that." — `initPickerFilter` (`FilterToolbar.init`), `#ag-kn-filter-btn`, `#ag-kn-filter-menu`, `#ag-kn-chips`, `#ag-kn-noresults`, `js/filter_toolbar.js`
- [x] Toggling a row updates its button in place ("✓ Added" / "Add") and re-applies the "Already added" facet — `syncPickerRow`
- [x] Filter engine destroyed when the picker closes or reopens — `destroyPickerFilter`, `initPickerFilter` (decided: React state unmounts with the dialog)

### Header actions, menu and sharing (agents.html uses)

- [x] Header "⋮" row menu (tooltip "More actions", aria "More actions for {agent}") — `wireBuilderMenu`, `chatRowMenu.trigger`, `[data-ag-build-menu]` (decided: `OverflowMenu` labels its trigger "More actions for {name}", `pat/PageHeader.tsx:162`)
- [x] Menu items: "Save as template…" (own, saved, not default), "Agent panel" (agent panel switch on, saved, not default), "Revert to draft" (ready and not shared/waiting), "Delete" (danger, not default) — `builderMenuActions`
- [x] Menu opens under the trigger (flips above near the bottom), first item focused; ↑/↓ wrap, Home/End, Escape closes and refocuses trigger; outside click, scroll or resize closes; re-click toggles (React: `OverflowMenu`) — `chat_row_menu.js` `open`, document `keydown`/`click`
- [x] Menu wires itself after the deferred script loads — `whenRowMenuReady` (decided: no deferred script)
- [x] Save as template dialog: "Save “{name}” as a template", sub copy, "Template name", "Description what it does and when to use it", hints "Your unsaved changes are saved first." / "Only you can use it until you share it from Templates.", Cancel / "Save template" ("Saving…") — `openSaveTemplate`, `submitSaveTemplate`
- [x] Save as template errors: "Give the template a name.", "Say what it does and when to use it.", "Your changes could not be saved, so the template wasn’t made. Try again.", server codes mapped (`SAVE_TPL_ERR`), fallback "The template could not be saved. Try again in a moment." — `submitSaveTemplate` (decided: shared `SaveTemplateDialog` / `saveTemplateProblem` from `/agents` map the same server codes; field-level messages replace the generic ones)
- [x] Save as template success toast "Saved “{name}” as a template. Only you can use it until you share it from Templates." — `submitSaveTemplate` (`appToast`)
- [x] Escape closes the Save-as-template dialog — `openSaveTemplate` keydown
- [x] Share button in the header (`data-ag-share`) with sharing tooltip; aria "Share. {state}. {tip}" — `headActionsHtml` (`.ag-share-btn`), `shareAgent`
- [x] Share opens the shared dialog for `resourceType: 'agent'` with title, `approvalRequired`, `draft` (status ≠ ready), `isAdmin`, return focus to trigger — `shareAgent`, `window.openShareDialog`
- [x] Share dialog served by the React island when mounted (`agnes:share-dialog-open` / `-saved` / `-declines-seen` / `-closed` events), else the classic dialog (React: `ShareDialog` directly) — `share_dialog.js` `openInIsland`, `spa_island_tags('src/islands/share-dialog/main.tsx')`
- [x] Draft agent warning in the dialog "This agent is still a draft. You can remove who has it, but mark it ready before you share it with anyone new." (React: `ShareDialog`) — `share_dialog.js`
- [x] Broad share confirmation "This share needs confirmation", "Share anyway" / "Cancel" (React: `ShareDialog`) — `share_dialog.js`
- [x] After save or declines seen the page re-fetches sharing and refreshes the header — `onSaved`, `onDeclinesSeen` → `refreshSharing`
- [x] Header status pill from the shared vocabulary: run states first ("{n} need you"/"Needs you", "Failed", "Running too long", "Running"), else "Unavailable" (owner deactivated), "Ready" or "Draft" — `headerStatusPill`, `statusPill`, `runStatusWords`, `runStatus.mark`
- [x] Header pill refreshed after `/api/v1/agents/index` loads — `loadRunStatus`
- [x] Agent avatar / display name from the shared agent mark (fallback robot glyph, "Untitled"/"Untitled agent") — `agentMarkHtml`, `agentName`, `agent_mark.js` `forAgent` / `agentLabel`
- [x] Sidebar/tab attention count "{n} schedule(s) need you" ("9+" cap), "Agents — …" rail label — `run_status.js` `setAttentionCount`, `refreshAttentionCount`

### Look under data-look=next

#### Differences

- [x] `builder.css` has no `html[data-look='next']` rules; the builder shell looks the same in both looks (React: `BuilderShell` and `patterns.css` carry both looks) — `app/web/static/css/builder.css`
- [x] Dark next palette: `.modal-card` (picker, Save as template), `.ds-dropdown-menu`, `.share-dialog__card`, `.chat-rowmenu`, `.fbar-menu` use the floating surface (`--ds-surface-float`, hover `--ln-float-hi` mix) (React: design-system dialogs and menus follow the look) — `look-next.css` (`[data-look="next"][data-palette="next"][data-theme="dark"]`)
- [x] Next palette: status-mark labels for failed / needs-you / stuck / running in secondary ink (header status pill, schedule marks) (React: `StatusMark`) — `look-next.css` `.status-mark__label`

## Slice 2 — knowledge, capabilities, connections and surfaces

### Knowledge

#### Attached list

- [x] Empty: "Nothing grounded yet." / "Say what it should know — “ground it in our sales data” — and the builder attaches it. Or add one by hand." / "+ Add data, memory or files" — `knowledgeBody`, `emptySlot`
- [x] Data gap note (template's suggested data missing) above the list — `knowledgeBody`, `dataGapHtml`
- [x] Artifact reach note "This agent can read every artifact you can open, and comment where comments are open." when switch on — `artifactReachNote`
- [x] Attached rows: name, kind tag (Data / Memory / File), meta, description, "Remove" — `knowledgeRow` mode attached, `data-ag-kn`
- [x] Footer button "+ Add data, memory or files" — `knowledgeBody` `data-ag-add="knowledge"`
- [x] Unknown id on someone else's agent: "Data you can’t see" · "Not available to you" · "It’s attached, but you don’t have access to it. The owner can say what it is." — `unknownKnowledgeRow`
- [x] Unknown id no longer shared: "{name}" · "Not shared with you" · "It’s still attached, but you can’t see it any more, so the agent can’t use it either. Ask an admin to share it with you again, or remove it." — `unknownKnowledgeRow`, `ATTACHED_NAMES`
- [x] Unknown id deleted: "A deleted source" · "Deleted" · "It was deleted, so the agent can’t use it. Remove it to tidy up." — `unknownKnowledgeRow`
- [x] Knowledge count excludes deleted ids for own agents — `knowledgeCount`

#### Knowledge picker

- [x] Picker "Add data, memory or files", sub "Everything you can reach. Adding it here never widens what the person talking to the agent may see.", search "Search data, memory & files…", foot links Catalog (`/catalog`) and Files (`/artefacts`) — `PICKERS.knowledge`
- [x] Rows toggle "Add" / "✓ Added" — `knowledgeRow` mode pick
- [x] Library FilterToolbar: Filter button, menu "Filter the pool", "Kind" facet (only when ≥2 kinds, with counts), "In this agent → Already added" toggle, "Clear all", chip row, live item count — `kindControlsHtml`, `kindChipsHtml`, `initPickerFilter` (React: `FacetFilter` + `FacetChips`, count under the search)
- [x] Search matches name, description and kind words — `knowledgeRow` `data-search` (decided: `matchesAllTerms`, per list-quick-filter)
- [x] No results "Nothing here matches that." — `#ag-kn-noresults`
- [x] Empty pool "Nothing you can access yet — add data or memory from the Catalog, or upload files in Files." — `knowledgeRows`

### Capabilities and connections

#### Attached list

- [x] Marketplace load failure: "Could not load the marketplace right now — try reloading the page." — `capabilitiesBody`, `pluginsErr`
- [x] "Loading…" while plugins or connections load and nothing attached — `capabilitiesBody` (decided: a skeleton, D19)
- [x] Empty: "No tools yet." / "Tell the builder what it should be able to do and it picks the plugin or skill. Or add a plugin, skill or connection by hand." / "+ Add a plugin, skill or connection" — `capabilitiesBody`
- [x] Attached plugin rows: name, type tag (Plugin / Skill / Agent Template), category, description, "Remove" — `capabilityRow`, `TYPE_LABEL`, `data-ag-cap`
- [x] Unknown plugin: humanised id name, "Loading" while marketplace loads, else "Not available" / "It was removed, or it’s no longer shared with you, so the agent can’t use it. Remove it, or ask an admin to share it again." — `unknownPluginRow`, `pluginLabel` (decided: "Loading" is a skeleton, D19)
- [x] Attached connection rows: name, "Connection" tag, "Read-only" / "Can change data" (or "Prepaid" / "Spends prepaid credit"), first 6 tools "+{n} more", "Remove" — `connectionRow`, `data-ag-conn`
- [x] Write warning "Some tools change data in the connected system — your admin has to allow writes for your groups, otherwise the agent gets the read-only ones." — `connectionRow`
- [x] Purchased access note "Prepaid access bought with the Agent Wallet. [Some tools run paid actions at the Merchant and use up the access’s prepaid credit, without asking first. ]It uses the access’s own credential, never yours." — `connectionRow`
- [x] Unknown connection: "Loading" while loading; "A connection you can’t see" · "Not available" + removed/unshared text — `unknownConnectionRow` (decided: "Loading" is a skeleton, D19)
- [x] Unknown connection needing sign-in: "Sign in needed" / "Sign in to {name} so the agent can use it." with "Sign in" link; expired: "Sign-in expired" / "Your sign-in to {name} expired, so the agent can’t use it until you reconnect." with "Reconnect" (OAuth → `/api/mcp/sources/{id}/oauth/authorize`, else `/settings/connections`) — `unknownConnectionRow`, `loadMyConnections`
- [x] Signed in but no tools: "No tools for you" / "You’re signed in, but none of its tools are available to you right now. Ask an admin which tools your groups can use." — `unknownConnectionRow`
- [x] Withheld connection row: "{source name|A connection you cannot see}" · "Connection" · "Not available to you" (+ "one of the unavailable connections above"), list "Not available to you:" with "{tool} — {detail}" — `withheldConnectionRow`, `withheldToolsHtml`
- [x] Footer button "+ Add a plugin, skill or connection" — `capabilitiesBody`
- [x] Card warning lines: "Couldn’t check which connected tools work, so some may fail when it runs.", "Tool availability not checked for this engine", "1 tool isn't available to you" / "{n} tools aren't available to you"; "{n} tool(s) is/are limited"; "{n} more unavailable" — `withheldCardLine` (decided: the list card is hidden in the builder, so the line is a `Note` at the top of Capabilities)

#### Capabilities picker

- [x] Picker "Add a plugin, skill or connection", sub "Any plugin, skill or connected system (MCP server) available to you — not only the ones your agents already use.", search "Search plugins, skills & connections…", foot "Browse the full set in the Catalog." (`/catalog?kind=plugins`) — `PICKERS.capabilities`
- [x] Pool = curated ∪ community store, de-duped, in-stack first then alphabetical — `loadMarketplace`
- [x] Plugin rows toggle "+ Enable" / "✓ Enabled", "Agents can use this" for installed items — `capabilityRow` mode pick
- [x] Connection rows toggle "Add" / "✓ Added" — `connectionRow` mode pick
- [x] Search (case-insensitive substring) over name, description, category, type; connections over name, "connection mcp", tool names — `matchesQuery`, `connectionMatches`, `capabilityRows` (decided: `matchesAllTerms`, case- and accent-blind with every term required, per the list-quick-filter principle)
- [x] No match "No plugins or skills match “{q}”." — `capabilityRows`
- [x] Nothing available "No plugins or skills are available to you yet — browse the Catalog." — `capabilityRows`
- [x] No connections: "No connections yet. Register an MCP server in MCP sources." (admin, `/admin/mcp-sources`) / "No connections yet. Ask an admin to register an MCP server."; load error "Could not load connections right now — try reloading the page." — `connectionEmpty`

#### Picker behaviour

- [x] Picker is a modal (`.modal-backdrop > .modal-card`), opened by section "+" / add buttons; search cleared and focused on open — `openPicker`, `pickerHtml`, `BuilderShell.picker` (decided: `DialogShell` `size="large"`, search focused through `initialFocusId`)
- [x] Search shown/total count — `pickerHtml`
- [x] Typing re-renders only rows (keeps focus) — `renderPickerRows` (React: only the list re-renders)
- [x] Toggle in picker updates the row and the config pane in place without closing the modal — `afterIngredientChange`, `syncPickerRow`
- [x] Closing destroys the filter engine — `closePicker`, `destroyPickerFilter` (React: the picker unmounts with its filter state)

#### Connection pool loading

- [x] Connections grouped by source from `GET /api/mcp/passthrough/tools` (name, sign-in kind, tools with mutating flag), sorted by name — `loadConnections`
- [x] Purchased wallet accesses added as "Purchased access: {adapter} (expires {YYYY-MM-DD|?})", active only, paged up to 25 pages — `loadPurchasedAccess`

#### Sign-in modes (attached connection, not purchased)

- [x] Agent's own token: "Signs in with the agent’s own token — everyone who uses this agent goes through it." + "Replace token" + "Remove token" — `signInHtml`
- [x] Shared login: "Signs in with one shared login your admin set up — it works the same for everyone." (+ "Give the agent its own token") — `signInHtml`
- [x] Shared agent, each person: "Signs in with your own account. If it does not work, connect your account in Plugins." (`/plugins?sel=mcp_source:{id}`) or "Library." (`/library?view=connections&sel=…`) depending on nav — `signInHtml`
- [x] Shared agent, owner: "Signs in with its owner’s account — here you act as them."; owner only: "Kept to its owner — these tools are not available to you in this agent." (+ withheld tools) — `signInHtml`
- [x] Owner: question "When someone you share this agent with uses {name}, whose account does it use?" with options "Their own account" (Recommended), "My account", "Nobody else" and their descriptions, `aria-pressed` — `signInHtml`, `signInOptions` (decided: a `RadioGroup` `radio-block` group instead of `aria-pressed` buttons)
- [x] "Or give the agent an account of its own — then everyone uses that, whatever you pick above." + "Give the agent its own token" (owner, not personal OAuth, saved agent, creds loaded) — `signInHtml`
- [x] Picking "My account" confirms "Let them use your {name} account?" / "People you share this agent with will act as you there instead of signing in themselves. They see what you see, and whatever they change is changed in your name." / "Use my account" (danger) / "Cancel" — `setSignInMode`
- [x] Default mode each_person is stored by deleting the key; a change marks unsaved — `setSignInMode`, `signInMode`

#### Agent credentials

- [x] Creds loaded for own saved agents from `GET /api/v1/agents/{id}/credentials` (mcp_source kind); failure hides token actions — `loadAgentCreds`
- [x] Token form: "Token for {name}" / "New token for {name}" "— write-only: stored encrypted, never shown again", placeholder "The bot token or key for this system", "Cancel", "Save token" / "Saving…" — `credFormHtml`
- [x] Empty token error "Paste the token first." — `saveAgentCred`
- [x] Save `PUT …/credentials/mcp_source/{source}`; toast "Token saved — the agent now signs in with its own token there."; error inline (server message or "Could not save the token — try again.") — `saveAgentCred`, `credErrorText`
- [x] Remove confirm "Remove the agent’s own token?" / "The stored token is deleted. From the next call this connection signs in the way it did before." / "Remove token" (danger) / "Cancel" — `removeAgentCred`
- [x] Remove `DELETE` (404 ok); toast "Token removed." or "Could not remove the token — try again." — `deleteAgentCred`

#### Tools for you (toolset)

- [x] "Tools for you" heading, meta "tools from connected systems, checked when you opened this agent"; only for saved agents — `toolsetHtml`
- [x] "Checking…" while loading; error "Could not check this agent’s tools right now." — `toolsetHtml`, `loadToolset` (decided: a skeleton, D19)
- [x] Check failed "Could not check this agent’s tools: {message}"; not supported "Not checked: {message}" — `toolsetBodyHtml`
- [x] Tool rows: name, "Works" / "Not available", source, " · you may be asked to approve each use", message + remedy when unavailable — `toolsetRowHtml`
- [x] Unavailable sources rows; "{n} more tool(s) are unavailable; the agent’s owner can say why."; empty "This agent uses no tools from connected systems." — `toolsetBodyHtml`

### Surfaces (definitions in range)

- [x] Surface list: "Web chat" (The chat on this site, base), "Slack" (As a Slack app in your workspace), "Telegram" (As a Telegram bot), "Claude Code / CLI" (In analyst workspaces via agnes), "MCP" (As a tool server for other AI clients) — `SURFACE_DEFS`

### Surfaces

- [x] Note "Web chat is where this agent runs today — every card's Chat opens it. The other surfaces are being rolled out one by one; marking one records where you want this agent once it lands, and publishes nothing yet." shown first — `surfacesBody`
- [x] Rows Web chat ("The chat on this site", "base" badge), Slack ("As a Slack app in your workspace"), Telegram ("As a Telegram bot"), Claude Code / CLI ("In analyst workspaces via agnes"), MCP ("As a tool server for other AI clients") — `SURFACE_DEFS`, `surfacesBody`
- [x] Web chat toggle always on and disabled, label "✓ On" — `surfacesBody`
- [x] Other toggles "+ Mark planned" / "✓ Planned" with `aria-pressed` — `surfacesBody`, `[data-ag-surf]`
- [x] Section header note "where it runs", sub "Web chat today; the rest as each surface lands." — `cfgBodyHtml`
- [x] Summary "Web chat" or "Web chat · N planned" — `surfaceSummary`, `plannedSurfaces`
- [x] Picker rows' Add buttons repaint "✓ Added" / "Add", set `data-added`, and re-apply the "Already added" facet — end of picker sync before `plannedSurfaces` (React: "Already added" is derived from the live attached list)

### Configuration controls (delegated clicks)

#### Controls

- [x] Tone choice — `[data-ag-tone]` (slice 1 `IdentitySection`)
- [x] Knowledge, connection and capability toggles — `[data-ag-kn]`, `[data-ag-conn]`, `[data-ag-cap]`, `afterIngredientChange`
- [x] Surface (channel) toggle, base surfaces fixed — `[data-ag-surf]`, `SURFACE_DEFS`
- [x] Credential form open/cancel/save/remove — `[data-ag-cred-open]`, `[data-ag-cred-cancel]`, `[data-ag-cred-save]`, `[data-ag-cred-del]`
- [x] Sign-in mode — `[data-ag-signin-mode]`, `setSignInMode`
- [x] Picker open/close, backdrop click, Escape closes — `[data-ag-add]`, `[data-ag-pick-close]`, `[data-ag-pick-backdrop]`, keydown Escape
- [x] Picker search filters rows and count "N of M" (knowledge handled by FilterToolbar) — input `[data-ag-search]`, `renderPickerRows`
- [x] Status toggle saves — `[data-ag-status]`, `toggleStatus` (slice 1 header)
- [x] Save saves all, then rerenders — `[data-ag-save]`, `saveAll` (slice 1 header)
- [x] Back leaves the builder (with unsaved check) — `[data-ag-back]`, `leaveBuilder` (slice 1 header and `LeaveGuard`)
- [x] Share — `[data-ag-share]`, `shareAgent` (slice 1 header)
- [x] Voice call button — `[data-ag-call]`, `AgnesVoiceCall.start` (slice 6, voice) (decided: the `[data-ag-call]` button is rendered only on list cards, `agents.html:1437,1443`; the builder has none)
- [x] "More" menu open state remembered — `toggle` handler `[data-ag-more]`, `moreChoice` (React: `ConfigPane` keeps the open state while the page is open)

## Slice 3 — builder conversation, turn card, attachments, templates

### Builder conversation

#### Starters and opening

- [x] Opening message for a new agent: "Hi! I will help you build an agent. You can say something like, “an agent that answers pipeline questions for the sales team” or “something that looks up policies from the handbook.”\n\nWhat would you like it to do?" (markdown) — `openingMessage`
- [x] Edit opening: "What should change in {name}? Tell me in your own words, like “also cover refunds” or “keep the answers shorter,” and I will update the setup on the right." — `openingMessage`
- [x] Brief opening: "I'll draft this agent from your description and fill in the setup on the right. Then tell me what to change." / "Your description is in the box below. Press send to let Agnes draft it." — `openingMessage`
- [x] Template opening: "Starting from {name}. Tell me what to change, or save it as it is." — `openingMessage`
- [x] Starter chips "An agent for pipeline questions", "Something that answers HR policy questions", "A finance agent for margin and revenue"; only for a new agent, before any user message, not busy, model available; they prefill the composer — `DEFAULT_CHIPS`, `createChips`, `startersApply`
- [x] About block "An **agent** is a focused assistant built from your own stack — what it knows, what it can do, and where your team reaches it. It runs on your permissions, never anyone else's." — `aboutHtml`

#### Transcript and turn states

- [x] No model: notice for "configuration on the right", transcript without composer activity — `convHtml`, `BuilderShell.noModelNotice`, `llmUnavailable`
- [x] Replies render as sanitized markdown, the owner's rows as escaped text — `convHtml`, `BuilderShell.replies`
- [x] Busy row shows streamed prose, else phase label ("Opening a session…", "Starting the agent…") or "Thinking…" — `convHtml`, `BuilderPreview.phaseLabel`
- [x] Question and approval cards replace the busy row; text said before the card stays as a row — `convHtml`, `BuilderShell.question/approval`, `qSel`
- [x] Fallback notice once after switching to the one-shot builder — `fallbackShown`, `BuilderShell.fallbackNotice`
- [x] Engine notice naming the scripted stand-in engine — `createPaneParts`, `BuilderShell.engineNotice`, `convEngine`
- [x] "Left {the name, the role and the instructions} as you had it/them." after a reply — `keptNote`, `FIELD_WORDS`
- [x] Polite live region holding the turn note and the turn card — `convHtml`, `.sk-turn-out`, `turnCardHtml`
- [x] Turn ended with no answer: "That turn ended without an answer — the assistant stopped before it replied. Nothing was changed; try again." or "… What it proposed is in the configuration, unsaved — keep it, or try again." — `builderEngine.onUpdate`
- [x] Engine error ends the turn and shows the error — `builderEngine.onUpdate` (`be.err`)
- [x] Reply that can't be parsed shown as text with note "The configuration could not be read from this reply." — `engineReplyText`
- [x] Server-refused message: owner's text and file handed back to the composer, row removed — `builderEngine.onRefused`, `handBack`

#### Composer

- [x] States: busy (Send becomes Stop, typing allowed), readonly with no model (text selectable), idle — `createComposerState`
- [x] Placeholder "Tell me what this agent should do — or attach a file…", "Add a note, or just send it." with a file, "No AI is configured here — fill the configuration on the right by hand." — `createPlaceholder`
- [x] New agent hint "Sending a message saves this agent as a draft." or, with a prefilled brief, "Press send to let Agnes draft it. Sending saves this agent as a draft." — `createPaneParts`, `[data-ag-save-hint]`
- [x] Draft text survives re-renders from the config panel — `convDraft`

#### Engine session

- [x] Session opened as the owner on their default agent (profile `agent-builder`, title "Agent builder · {name or 'New agent'}", context agent id, unsaved config, plugin candidates ≤60) — `builderEngine.sessionExtras`, `pluginCandidates`
- [x] Resolve label "Preparing the assistant…", noun "The assistant" — `builderEngine`
- [x] `agent_builder_propose` tool calls merged into the panel mid-turn, in call order — `onToolCall`, `engineReplyPatch`, `patchQueue`
- [x] Final reply parsed and sanitized by the server, then merged; results for an agent the owner left are dropped — `engineReply`, `engineReplyText`
- [x] Owner edits made during a turn stay the owner's for later proposals of that turn — `turnSent`, `mergePatch`
- [x] Falls back to the one-shot builder when no session can be opened — `engineTransport`, `sendOneShotTurn`

#### Restore conversation

- [x] Reopening an agent restores its last builder conversation (newest 2,000 messages, 200-per-page walk, max 200 pages) — `restoreConversation`, `fetchAllMessages`
- [x] Restored user rows show only what the owner typed (appended notes and attachment text cut) — `ownWords`
- [x] Restored assistant rows strip `builder_patch`, `next_actions`, `sources` fences, including half-open ones — `readerProse`
- [x] Tool calls are not replayed as messages — `restoreConversation`
- [x] Restore abandoned if the owner already sent, switched agent or a session started — `restorable`
- [x] Restore failures are silent (fresh conversation) — `restoreConversation` catch
- [x] After restore, the next turn relays the whole configuration once — `convResumed`

#### Reset on agent switch

- [x] Switching agents clears transcript, draft, file, offers, undo, notes, tab (back to Create), pending section and About preview; restarts (archives) the preview; resets engine session — `resetBuilderPanes` (decided: the tab lives in the URL, so opening another agent starts on Build; `useBuilderPreview` restarts the preview when the agent id changes)

### Attachments

- [x] Paperclip label "Attach a file or a screenshot to the conversation" (engine) / "Attach a file to the conversation" (one-shot); shown even with no model — `createAttach`
- [x] Attached file chip with name, meta and note "Opened by the assistant as a picture." / "Read as notes to build from." — `createAttach`, `attachMeta`
- [x] Accepted text types: Markdown, plain text, logs, SQL, CSV, TSV, JSON or YAML; max 512 KB — `CHAT_FILE_ACCEPT`, `CHAT_FILE_KINDS`, `MAX_CHAT_FILE_BYTES`
- [x] Binary formats (pdf, docx, pptx, xlsx, key, pages, numbers, rtf, odt, zip, images as text) refused by extension — `BINARY_EXT_RE`
- [x] Images png/jpg/gif/webp up to 640 KB — `IMAGE_ACCEPT`, `MAX_CHAT_IMAGE_BYTES`
- [x] Text cut at 20,000 characters so the page can say "the first 20,000 of 84,000 characters" — `MAX_ATTACH_CHARS`
- [x] Only the last picked file lands; a removed or switched-away read never lands — `fileReadGen`, `fileEpoch`
- [x] A file turn fills empty fields and only offers replacements for fields the owner already has — `turnFile`, `turnOrigin`, `convOffer`
- [x] Undo of what a file turn or a Replace wrote — `convUndo`

### Composer

#### Send and stop

- [x] Enter sends, Shift+Enter new line — keydown handler `[data-ag-comp]`, `submitComposer`
- [x] Send while a turn runs does nothing (text stays, nothing queued) — `submitComposer`
- [x] Build: a file with no typed text is a complete request — `submitComposer`
- [x] Box cleared only once the message is taken; refused message stays — `submitComposer`
- [x] Send/Stop click returns focus to the composer (#2823) — `focusComposer`
- [x] Composer auto-grows up to 140px — `input` handler `[data-ag-comp]`, `handBack` (decided: `PromptInput` grows to `maxRows` 6, about the same height)
- [x] Composer draft held as state, survives rerenders — `paneFor().setDraft`, `convDraft`
- [x] Failed message handed back into the composer, ahead of newly typed text, without stealing focus — `handBack`
- [x] Stop on Build: engine cancel (no "ended without an answer" notice), one-shot abort — `stopBuilderTurn`
- [x] Stop on Preview cancels the preview turn — `paneFor('preview').stop`
- [x] Restart preview: fresh session, no confirm, works mid-turn, keeps composer text — `restartPreview`, `[data-ag-restart]`
- [x] Chips prefill the composer, never send — click `[data-ag-chip]`, `BuilderShell.prefillComposer`

#### Engine cards

- [x] Question card: pick option, free-text "other", submit answers, dismiss — click `[data-ag-qopt]`, `[data-ag-qsubmit]`, `[data-ag-qdismiss]`, input `[data-ag-qother]`
- [x] Approval card decide — click `[data-ag-approve]`, `decideApproval`
- [x] Cards route to the Preview or Build engine by tab — click handler (`onPv`) (decided: each pane renders and answers its own cards)

### Builder conversation turns

#### Sending

- [x] New agent: first message saves the draft first (shown optimistically), then sends; save failure hands back text and file — `sendBuilderTurn`, `isNewAgent`, `saveAgent`
- [x] Message over the limit becomes an attachment (`longTextToFile`) — `sendBuilderTurn`, `BuilderShell.MAX_MSG_CHARS`
- [x] Screenshot on one-shot transport refused: toast "The assistant is not running as a chat any more, so a screenshot cannot be sent — remove it and say in words what it shows." — `sendBuilderTurn`
- [x] Transcript line for a message with a file "[Attached {name} · {meta}]" — `visibleText`, `attachTranscriptLine`
- [x] Engine turn: opening directive on the first turn only (no file), hand-edit note, attached-file block, image block — `sendEngineTurn`, `OPENING_DIRECTIVE`, `handEditNote`, `attachedBlock`, `imageBlock`
- [x] Hand-edit relay: "Edited by hand since your last reply" / resumed "Picking this conversation up again; the configuration now holds"; values over 2000 chars not relayed and kept as owner wrote — `handEditNote`, `HAND_EDIT_RELAY_MAX`, `handKept`
- [x] Image upload delivery warning shown as info toast — `sendEngineTurn`
- [x] Engine failures 401/403/503/429 or 400 profile fall back to the one-shot transport silently (console warn) — `shouldFallBack`, `sendEngineTurn`
- [x] Fallback with an image: toast "The assistant cannot run as a chat here, so the screenshot was not sent — say in words what it shows." — `sendEngineTurn`
- [x] Other engine failure shows the error in the pane, hands back text and file; Stop before open shows no error — `sendEngineTurn`, `convErr`
- [x] Switching agent mid-send drops the result — `sendEngineTurn` (`cancelled`)
- [x] One-shot turn: posts history, working config, plugin candidates, attachments with `apply:false`; reply clipped and history trimmed — `sendOneShotTurn`, `BuilderShell.turn`
- [x] One-shot `llm_unavailable` latches no-model state, file not handed back — `sendOneShotTurn`, `llmUnavailable`
- [x] One-shot failure: error in pane (none for Stop), text handed back, optimistic row removed — `sendOneShotTurn`
- [x] Engine name shown from reply — `convEngine`

#### Merging the patch

- [x] Patch merged into the unsaved working copy, nothing saved until Save — `mergePatch`
- [x] Field focused or edited since send is kept (owner's) — `mergePatch`, `convKept`
- [x] Bound prompt: instructions patch ignored — `mergePatch` (`prompt_binding`)
- [x] File turn never switches a surface off (only additions) — `mergePatch` (`surfaces`)
- [x] File turn writing an identical value reports nothing — `mergePatch`
- [x] File turn over owner-filled name/role/instructions/greeting/tone/knowledge/plugins becomes an offer; empty replacement kept (except tone) — `mergePatch`, `OFFERABLE`, `ownerHas`
- [x] Placeholder "untitled" name, default tone "concise" and stock greeting don't count as owner's — `ownerHas`
- [x] File turn that changed nothing: note "Nothing in the configuration changed from {file}. Tell the builder what to take from it, or edit the configuration by hand." — `noteIfFileTurnChangedNothing`
- [x] Previous turn's Undo retired only when the next turn answers — `retirePreviousUndo`

### Turn card, diff and undo

#### Card

- [x] Card hidden while a turn runs; group aria "What this turn did" — `turnCardHtml`
- [x] Foot "Changes the configuration on the right. Nothing is saved until you press Save." when an offer is open — `turnCardHtml`
- [x] Undo row "Wrote {fields} from {file}." with line shape "−N +M line(s)" (prefixed "instructions" when several fields) — `undoRowHtml`, `diffShape`, `fieldWords`
- [x] "Show what changed" / "Hide the changes" toggles a line diff (±2 lines context, ⋯ gaps, aria "What changed") — `undoRowHtml`, `lineDiff`, `diffHtml`, `[data-ag-offer="diff"]`
- [x] Diff skipped for very large texts — `lineDiff` (n*m > 400000)
- [x] Undo restores the fields, flashes them, note "Put {fields} back." — `actOnTurnCard('undo')`
- [x] Undo of a Replace hands the proposal back closed ("Put {fields} back. The version from {file} is still here.") — `actOnTurnCard('undo')`, `shutRowHtml`
- [x] Offer row "{file or That file} would rewrite {fields}." + "N lines" + "What’s there now stays until you choose." — `offerRowHtml`
- [x] Offer lists each non-instructions field "Label: before → after" (Name, Role, Greeting, Tone, Data & resources, Capabilities; items by name, "(none)", "(empty)", "+N more", 120-char clip) — `offerChangesHtml`, `FIELD_LABEL`, `shortValue`, `itemName`
- [x] Proposed instructions shown in a peek; over 8 lines collapsed behind "Show the text" / "Hide the text" — `offerRowHtml`, `OFFER_PEEK_LINES`, `[data-ag-offer="peek"]`
- [x] "Replace {field}" / "Replace all" applies the offer with Undo — `actOnTurnCard('take')`
- [x] "Keep current" closes the offer: "Kept what was there. The version from {file} is still here." — `actOnTurnCard('keep')`, `shutRowHtml`
- [x] "Show it again" reopens; "Discard it" note "Discarded the version from {file or the file}." — `actOnTurnCard('show'|'drop')`
- [x] New file's proposal replacing an old one: note "The proposal from {file} was replaced by this one." — `recordFileTurn`
- [x] Offer withdrawn when its fields change: "Withdrew the proposal for {fields}: that field has / those fields have changed since it was made." — `settleTurnCard`
- [x] Undo dropped silently when its fields changed since — `settleTurnCard`

### Attachments

#### Picking and dropping

- [x] Paperclip opens file input; accepts text kinds, plus images on engine transport — click `[data-ag-attach]`, `#ag-chat-file-input`, `CHAT_FILE_ACCEPT`, `IMAGE_ACCEPT`
- [x] Remove attachment — click `[data-ag-attach-rm]`
- [x] Drop a file on the conversation pane (Build tab only), dragover highlight `.is-dragover` — `chatDropZone`, drag handlers (React: the shared `BuilderShell` `chatDrop` option, off on the Preview tab and for a read-only agent)
- [x] Drops elsewhere on the builder don't navigate away — window `dragover`/`drop` guard
- [x] Paste a file into the Build composer attaches it; text-with-file paste left to the textarea — `paste` handler
- [x] Paste pushing past the message limit becomes notes ("Pasted text"); typed part kept as the message when it fits — `paste` handler, `longTextToFile`, `PASTED_NAME`
- [x] Composer meta line "N words", or "first 20,000 of N characters", image size — `attachMeta`, `fmtSize`

#### Refusals and toasts

- [x] Busy: "One moment — the assistant is still answering." — `takeChatFile`
- [x] No model: "No AI is configured here, so nothing can read that file. Fill the configuration on the right by hand." — `takeChatFile`
- [x] PDF/Word etc.: "{name} can’t be read here yet — the builder reads text files. Export it as Markdown or plain text, or paste the part that matters into the message." — `takeChatFile`
- [x] Other binary: "The builder reads Markdown, plain text, logs, SQL, CSV, TSV, JSON or YAML files[ and screenshots]. {name} is not one of those — copy the part that matters into a .md file, or paste it into the message." — `takeChatFile`, `CHAT_FILE_KINDS`
- [x] Over 512 KB: "That file is {size}, over the 512 KB this takes. Only the first 20,000 characters of a file are read anyway — paste the part that matters instead." — `takeChatFile`, `MAX_CHAT_FILE_BYTES`
- [x] Empty: "That file read as empty." — `takeChatFile`
- [x] Mojibake: "That file is not UTF-8 text — it reads as garbled characters. Re-save it as UTF-8, or paste the part that matters." — `takeChatFile`
- [x] Read error: "Could not read that file." — `takeChatFile`
- [x] Several files: "Took {name} — one file at a time, so {others} was/were not attached. Drop another when this one is sent." — `takeChatFile`
- [x] Async read discarded if agent changed meanwhile — `takeChatFile` (`fileEpoch`, `fileReadGen`)
- [x] Long text over 512 KB: "That text is over 512 KB, too long to attach. Only the first 20,000 characters would be read anyway — paste the part that matters." — `longTextToFile`
- [x] Long text with a file attached: "That is too long for a message, and a file is already attached. Send or remove the file first, or shorten the text to 4,000 characters." — `longTextToFile`
- [x] Long text converted: info "That text is longer than a message can be, so it is attached as notes instead." — `longTextToFile`

#### Images

- [x] Images (not HEIC) taken as screenshots, renamed safe (`screenshot-<ts>.ext`), composer focused — `takeImage`, `imageUploadName`, `isImageFile`
- [x] No engine: "A screenshot needs the assistant to run as a chat, which is not available here right now — say in words what you see, or paste the text itself." — `takeImage`
- [x] Over 640 KB: "That image is {size}, over the 640 KB a conversation turn can carry. Crop it to the part that matters." — `takeImage`, `MAX_CHAT_IMAGE_BYTES`
- [x] Upload with 20 s timeout: "Couldn’t attach the image. Try again."; no session "The conversation could not be opened for the image."; 413 "The image is too large to attach."; else "The image could not be uploaded (HTTP N)." or server detail — `uploadImage`

### Templates

#### Prefill and picker

- [x] `?template=<id>` creates a draft from the server prefill (name, role, instructions, tone, greeting, knowledge) — `createAgent`, `templatePrefill`, `#ag-template-prefill`
- [x] Unavailable template: persistent toast "Could not open that template: {error or it is not available to you.}" — `createAgent` (decided: the builder stays on a blank draft instead of returning to the list)
- [x] Data gaps note: "This template works best with X data, which isn’t/aren’t on this instance. Pick similar data." / "It also uses X data, which you don’t have access to. Ask an admin, or pick similar data." — `dataGapHtml`
- [x] Suggested schedule "Suggested: {words} (your time)" with Keep/Remove chips and hint "It’s added when you save the draft." / "It won’t be added. You can add schedules after you save."; Schedules section opened (decided: Keep/Remove as a `ToggleGroup`) — `suggestTemplateSchedule`, `templateScheduleHtml`, `keepTemplateSchedule`, `[data-ag-tpl-sched]`
- [x] Suggested schedule created on first save (default prompt "Run your usual check and report what you find."); failure toast "Saved, but the suggested schedule could not be added: …" — `createTemplateSchedule`
- [x] Template picker modal "Start from a template" / "A template gives your agent its role and instructions. You choose what it can reach.", rows (fallback "Untitled template"), "Start blank", "Cancel" — `openTemplatePicker`, `closeTemplatePicker` (decided: the React /agents gallery (D40, `NewAgentGallery`) is the picker; the builder no longer has one)
- [x] Picking a template navigates to `/agents/build?template=<id>`; Start blank creates a blank draft — click `[data-ag-tpl]` (decided: the gallery navigates to `/agents/build?template=<id>`, and "Start blank" lives there, D40)
- [x] New agent opens the picker when templates are installed, else a blank draft (waits for plugins) — click `[data-ag-new]`, `installedTemplates` (decided: New agent on /agents opens the gallery (D40); /agents/build has no New button)

#### Brief handoff

- [x] `?new=1` takes a brief from sessionStorage `agnes.agentBuilder.brief` (removed after read) — `takeBuilderBrief`, `routeFromQuery`
- [x] Brief auto-sent as the first turn; with no model it prefills the composer instead — `createAgent`, `opening`, `prefilledDraft`

### Builder conversation (Build tab)

#### Transcript

- [x] Transcript region `#ag-conv` (`role="region"`, `tabindex="0"`, aria "Conversation") — `BuilderShell.conversation`
- [x] Opening line as the first assistant row; markdown only for a new agent — `convHtml` (`openingMessage()`, `opening.kind === 'new'`)
- [x] "About" block under the opening line: agent icon tile and "An **agent** is a focused assistant built from your own stack — what it knows, what it can do, and where your team reaches it. It runs on your permissions, never anyone else’s." — `aboutHtml`, `BuilderShell.about`
- [x] Assistant rows rendered as sanitized markdown (`AgnesMarkdown.render`) in `.msg-body`; owner rows always escaped plain text — `BuilderShell.message`, `BuilderShell.replies`, `markdown_safe.js`
- [x] Owner and assistant told apart by alignment and surface (assistant has a dot), not colour alone — `BuilderShell.message`, `.ag-msg--me`, `.ag-msg-dot` (decided: the design system `MessageBubble` tells them apart by alignment and surface; no dot)
- [x] Per-message page note under an assistant row saying what the turn did to the configuration (muted, smaller) — `BuilderShell.message` `note`, `.ag-msg-note`
- [x] Busy row: streamed prose (markdown) once it arrives, else the session phase ("Opening a session…", "Getting the agent ready…", "Thinking…", "Running {tool}…", "Compacting the conversation…") or "Thinking…" on the one-shot transport — `convHtml`, `BuilderPreview.phaseLabel`
- [x] Streaming text hides ` ```builder_patch ` / ` ```next_actions ` trailers and a half-open code fence — `BuilderShell.visibleStream`
- [x] Text said before a parked card stays as a plain row above the card — `convHtml` (`cards && streamed`)
- [x] Error line in the transcript (`.ag-conv-err`) — `BuilderShell.conversation` `err`, `convErr`
- [x] "Left {the …} as you had it/them." note after a turn that kept owner-edited fields — `keptNote`, `FIELD_WORDS`
- [x] Turn outcome region is `aria-live="polite"` (turn note `.sk-patch-note`, turn card) — `convHtml` `.sk-turn-out`
- [x] Engine badge "Scripted stand-in — no AI credential is configured (or `AGNES_BUILDER_STUB` is set), so the replies are canned. The panel and Save work normally." when the turn reports `engine: 'stub'` — `BuilderShell.engineNotice`, `convEngine`
- [x] No-model notice "No AI credential is configured, so the assistant cannot draft anything. Fill the configuration on the right by hand — saving works normally." replaces greeting/error — `BuilderShell.noModelNotice`, `convHtml` (`llmUnavailable`)
- [x] Fallback notice "Answering without the chat engine — replies will not stream and the assistant cannot ask you questions. Everything else works the same." once the page switched to the one-shot transport — `BuilderShell.fallbackNotice`, `fallbackShown`
- [x] New-agent hint under the transcript: "Sending a message saves this agent as a draft." or, with a prefilled brief untouched, "Press send to let Agnes draft it. Sending saves this agent as a draft." — `createPaneParts` (`data-ag-save-hint`)

#### Composer

- [x] Composer states idle / busy / locked / readonly (unknown state throws) — `BuilderShell.composer`, `COMPOSER_STATES` (decided: the state is a typed union in `BuildPane`, so there is no unknown state to throw on)
- [x] Build composer: busy while a turn runs, readonly with no model, else idle — `createComposerState`
- [x] Placeholder "Tell me what this agent should do — or attach a file…"; with a file "Add a note, or just send it."; no model "No AI is configured here — fill the configuration on the right by hand." — `createPlaceholder`
- [x] Round icon Send (aria "Send", up arrow); while busy it becomes Stop (aria "Stop", square), textarea stays editable — `BuilderShell.composer`, `setComposerBusy` (`data-busy`)
- [x] Send disabled in locked/readonly; textarea disabled in locked, `readonly` (still selectable) in readonly — `BuilderShell.composer`
- [x] Enter sends, Shift+Enter inserts a newline — page `keydown` (`data-ag-comp`) → `submitComposer`
- [x] Textarea auto-grows to max 140px when prefilled — `BuilderShell.prefillComposer` (decided: `PromptInput` grows to `maxRows` 6)
- [x] Starter chips shown only for a new agent, idle, with a model, before a turn; aria "Put “{chip}” in the message box" — `createChips`, `BuilderShell.composerChips`
- [x] Clicking a chip fills the composer (cursor at end, focused), never sends — `BuilderShell.prefillComposer`, click `[data-ag-chip]`
- [x] Chips row is swapped in place (`data-ag-chips`) without touching the textarea — `renderConvPane`, `BuilderShell.composerChips`
- [x] Stop ends the turn in flight; focus returns to the composer — click `[data-ag-stop]` → `paneFor(kind).stop()`, `BuilderShell.abortTurn`, `focusComposer`

#### Turn transport and errors (one-shot)

- [x] Message over 20 000 characters refused locally: "That message is {n} characters and the limit is 20000. Shorten it, or put the long part in the configuration on the right." — `BuilderShell.turn` (`too_long`), `MAX_MSG_CHARS`
- [x] History trimmed to the last 40 rows before sending — `BuilderShell.trimHistory`, `MAX_HISTORY`
- [x] Reply clipped to 20 000 characters — `BuilderShell.clipMsg`
- [x] 60 s timeout: "That turn took longer than 60 seconds and was given up on. Try again." — `BuilderShell.turn` (`timeout`)
- [x] Stopped: "Stopped. Nothing was changed." — `BuilderShell.turn` (`stopped`)
- [x] 422 / array detail: "This conversation carries more text than one turn can send. Shorten your last message, or start a fresh one — the configuration keeps your work." — `BuilderShell.turn`
- [x] `builder_llm_unavailable`: server hint or "No AI credential is configured on this instance." (latches no-model state) — `BuilderShell.turn` (`llm_unavailable`)
- [x] Other HTTP failure: hint/message, else "The assistant could not answer (the server said {status}[, {kind}]). Your message is still here — try again, or fill the configuration on the right by hand." — `BuilderShell.turn`
- [x] Network failure: "Could not reach the server. Nothing was sent, and your message is still here — try again." — `BuilderShell.turn` (`offline`)
- [x] Bad response body: "Something went wrong reading the answer. Your message is still here — try again, or fill the configuration on the right by hand." — `BuilderShell.turn`
- [x] A failed or stopped turn hands the message (and attachment) back to the composer — `sendEngineTurn` catch, `handBack('create', …)`

#### Turn transport (chat engine session)

- [x] Builder conversation is a real chat session on the caller's default agent with profile `agent-builder`, title "Agent builder · {name|New agent}", context = agent id, unsaved config, up to 60 plugin candidates — `builderEngine = BuilderPreview({…})`, `sessionExtras`, `pluginCandidates`
- [x] One session per agent (keyed by agent id), re-adopted when the agent is reopened; not archived on leave — `builderEngine` `sessionKey`, `adopt`
- [x] Busy label while resolving: "Preparing the assistant…" — `builderEngine` `resolveLabel`
- [x] Each final reply is post-processed server-side before it shows (phase "processing" reads "Thinking…") — `builderEngine` `onAssistant` → `engineReply`
- [x] Configuration fills mid-turn from an `agent_builder_propose` tool call — `builderEngine` `onToolCall` → `engineReplyPatch`
- [x] Message refused by the server after acceptance: row removed, text and file handed back — `builderEngine` `onRefused`
- [x] Session cannot be opened (chat off, no grant, older server) → page falls back to the one-shot transport for the rest of its life — `engineTransport`, `sendOneShotTurn`
- [x] A turn that ended on the service's side (error, stop before first token, dropped socket) unlocks the composer — `builderEngine` `onUpdate`
- [x] Error copy in the conversation uses noun "The assistant" — `BuilderPreview.errorCopy` (`noun`)

### Attachments (Build composer)

- [x] Paperclip inside the input box; aria/title "Attach a file or a screenshot to the conversation" (engine) / "Attach a file to the conversation" (one-shot) — `createAttach`, `BuilderShell.composer`
- [x] Paperclip disabled while busy or a file is attached; title "One file at a time" — `BuilderShell.composer`
- [x] Paperclip shown even with no model (disabled with Send) — `createAttach`
- [x] Attached file chip replaces the suggestion chips: name (tooltip), meta, promise "Opened by the assistant as a picture." / "Read as notes to build from.", × (aria "Remove {name}") — `BuilderShell.attachedChip`, `createAttach`
- [x] File input accepts chat file types, plus images on the engine transport — click `[data-ag-attach]` (`CHAT_FILE_ACCEPT`, `IMAGE_ACCEPT`), `#ag-chat-file-input`

### Markdown safety (markdown_safe.js)

- [x] Assistant markdown sanitised: raw HTML parsed inert, dangerous elements/attributes and unsafe URL schemes stripped, SMIL animation and `foreignObject` removed — `AgnesMarkdown.render`, `isSafeUrl`
- [x] Page fails loudly if `marked` is not loaded first — `markdown_safe.js` (decided: the React head renders through the design system `Markdown` via `ProseBlock`, bundled, so there is no load order to fail)

## Slice 4 — preview chat, question and approval cards, recipient About view

### Preview / test chat

- [x] Preview is a real chat session with the agent; empty text "Talk to {name} the way your team will.", placeholder "Ask {name}…" — `previewPaneParts`
- [x] Notes: "A real session with this agent, as its owner saved it." (recipient), "A real session with this agent. Your first message saves it as a draft." (new), "A real session with this agent, using the configuration on the right." — `previewPaneParts`
- [x] Locked until named: "Start by defining your agent." — `previewPaneParts`
- [x] Sending saves first ("Saving configuration…"); a failed save refuses a fresh session: "The configuration could not be saved, so the preview did not start: {error}" — `preview.resolveSlug`
- [x] Recipient (no edit right) loads the agent instead; failure "The agent could not be loaded, so the preview did not start: {error}" — `preview.resolveSlug`
- [x] Stale banner when name, instructions, tone, greeting, knowledge, plugins or slug changed since the session opened (role/surfaces/status excluded); only Restart clears it — `previewStale`, `runtimeFingerprint`
- [x] Greeting shown is the session's own while live, else the field as typed — `previewGreeting`
- [x] Preview session archived on reload/navigation — `archiveOnLeave`
- [x] Session keyed by agent id, so a draft rename keeps the session — `preview.sessionKey`
- [x] Failed send hands the text back to the preview composer — `onHandBack`

### About view (recipient)

#### What it can reach

- [x] Reach loaded from `GET /api/v1/agents/{id}/reach` (no-store); stale result for another agent dropped — `loadReach`, `refreshReach`
- [x] Heading "It answers with your access, limited to" / "It answers with your access" / "What it can reach" (worded areas) — `reachInnerHtml`
- [x] Loading "Loading…", error "Couldn't load what this agent can reach. Reload to try again." — `reachInnerHtml`
- [x] Areas in order Data, Skills, Connections, Memory; item names joined with " · ", hidden "N item(s) you can't see" — `reachAreaHtml`, `AREA_ORDER`
- [x] Unchecked area "Couldn't be checked right now." — `reachAreaHtml`
- [x] Open-ended area "Everything you and {owner} can both reach" with "Includes …" and callout "Open-ended: for you, it can use anything you and {owner} can both reach, now or later." — `reachAreaHtml`, `reachInnerHtml`
- [x] Empty: "Nothing is attached yet, so it can't read data. It answers from its instructions." (ready) / "Nothing is attached to this agent yet." — `reachInnerHtml`
- [x] Acts-as callouts "{conn} acts as {owner}" / "{a, b} act as {owner}" with "Anything you change in … through this agent is changed under {owner}'s account."; hidden connections "N connection(s) you can't see act(s) as {owner}" — `reachInnerHtml`, `aboutCallout`, `possessive`
- [x] Per-item acts-as sentences under worded areas, marked broken when the owner's sign-in isn't ok — `reachAreaHtml`

#### State callouts

- [x] "Paused because {owner} left. An admin can transfer it to someone or delete it." — `aboutStateCallout`
- [x] "{owner} is still working on this agent. It may change or stop working." for a non-ready agent — `aboutStateCallout`
- [x] "Web chat is off on this instance" / "Nobody can talk to agents here until an admin turns it on." — `aboutStateCallout`
- [x] "None of your groups has web chat yet, so you can't talk to this agent." / "Ask an admin to add one of your groups." — `aboutStateCallout`
- [x] Unavailable tools "1 tool isn't available to you" / "N tools aren't available to you" listing "{source} · {tool}: {reason}" — `aboutToolsHtml` (decided: one `Note` list with the state callouts, D62)

#### Actions and via line

- [x] "Preview" / "Hide preview" toggle (`aria-pressed`), disabled with reason when chat is off, no chat group, or "Unavailable while the owner's account is deactivated." — `aboutActionsHtml`
- [x] "Chat →" linking `/chat?agent={slug}`, disabled with the same reason when chat isn't possible — `aboutActionsHtml`
- [x] Inline preview pane in About — `aboutPreviewHtml`
- [x] Via line: "Shared with you by {owner} · via {groups}", "Shared with everyone by {owner}", "Shared with you via {groups} · added by {admin|admins}", "Shared with everyone · added by {admin}", fallback "Shared with you by {owner}"; more than two groups "{first} +N" — `aboutViaLineHtml`

### Recipient (About) view

#### Layout and copy

- [x] Recipient (agent shared with you) gets the About page instead of the builder — `renderBuilder`, `isRecipient`, `renderAbout` (decided: the route renders a `DetailPage` instead of the `BuilderShell`)
- [x] Head with back label "All agents", avatar, title (fallback "Untitled"), status pill, About actions — `renderAbout`, `BuilderShell.head`, `headerStatusPill`, `aboutActionsHtml`
- [x] Via line ("Shared with you by X · via G", "Shared with everyone by X", "Shared with you via G · added by A/admins", "Shared with everyone · added by A", "Shared with you by X") — `aboutViaLineHtml`
- [x] Who line: "Only {first} can change it. Changes {first} makes reach you right away." or, owner deactivated, "Nobody can change it while {first}’s account is deactivated." — `renderAbout`
- [x] State callout — `renderAbout`, `aboutStateCallout`
- [x] "What it does" section with role or "No description yet."; "Opens with: {greeting}" — `renderAbout`
- [x] Reach block — `renderAbout`, `#ag-abt-reach`, `reachInnerHtml`
- [x] Tools block — `renderAbout`, `aboutToolsHtml`
- [x] Collapsible "How it’s instructed" with instructions in `<pre>` or "No instructions written yet." — `renderAbout` (decided: `CodeBlock` in a collapsed `DetailPage` section)

#### Preview toggle

- [x] Preview toggle opens an inline preview chat and focuses its composer; closing restarts the preview session — `[data-ag-abt-preview]` click handler, `aboutPreviewHtml`

### Preview / test chat (Preview tab)

#### Pane

- [x] Real session with the agent being edited (POST session with its slug, then WebSocket) — `preview = BuilderPreview({…})`, `open`
- [x] Empty state: cube icon and "Talk to {name} the way your team will." — `previewPaneParts` (`emptyText`), `BuilderShell.conversationEmpty`
- [x] Locked until the agent has a name: "Start by defining your agent." as text and placeholder, composer locked — `previewPaneParts` (`locked`), `BuilderShell.previewPane`
- [x] Placeholder "Ask {name}…" — `previewPaneParts`
- [x] Greeting rendered as the first assistant row (the session's greeting while live, else the field as typed); never sent — `previewGreeting`, `BuilderShell.previewPane`
- [x] User row shown immediately on Send, muted (`pending`) until on the socket — `BuilderPreview.send`, `.ag-msg--pending`
- [x] Busy row: streamed markdown with a status line of the running tool and "ran {tool}[ ×n], …" trail; before text, phase label + trail — `BuilderShell.previewPane`, `BuilderPreview.activityTrail`, `phaseLabel`
- [x] Busy label while saving first: "Saving configuration…" — `preview` `resolveLabel`
- [x] "still working — the first start on an instance is the slow one" revealed after 8 s on a phase-only busy row — `BuilderShell.message` (`slow`), `builder.css` `.ag-msg-slow`
- [x] Namespaced MCP tools shown by bare name ("Running {tool}…") — `bareTool`
- [x] Note line under the transcript: owner "A real session with this agent, using the configuration on the right."; new agent "A real session with this agent. Your first message saves it as a draft."; recipient "A real session with this agent, as its owner saved it." — `previewPaneParts` `noteText`, `BuilderShell.previewNote`
- [x] "Open in full chat →" link to `/chat?session={id}` once a session exists — `BuilderShell.previewNote` (decided: following it hands the session to chat instead of archiving it as the builder unmounts)
- [x] "Restart preview" button once there is a session or a message — `BuilderShell.previewNote`, `data-ag-restart`
- [x] Stale banner "Configuration changed since this preview started." with link and Restart, same height as the normal note (no layout shift) — `BuilderShell.previewNote` (`data-stale`), `previewStale`, `runtimeFingerprint`
- [x] Stale is judged on slug, name, instructions, tone, greeting, knowledge, plugins (not role, surfaces, status) — `runtimeFingerprint`
- [x] Sending while stale keeps the session; only Restart clears the banner — `preview` `sessionKey` (agent id), `restartPreview`

#### Session lifecycle

- [x] Send saves the agent first (same write as Save); save failure with no live socket: "The configuration could not be saved, so the preview did not start[: {error}]." — `preview` `resolveSlug`, `saveAgent`
- [x] Non-editor: agent re-read first; failure "The agent could not be loaded, so the preview did not start: {error}" — `preview` `resolveSlug` (`!mayEdit`)
- [x] Session reused while the key matches; dropped socket re-tickets the same session (`POST /api/chat/sessions/{id}/ticket`), falls back to a fresh one — `BuilderPreview.open`
- [x] Restart archives the old session (`DELETE /api/chat/sessions/{id}`) and blanks the pane; composer text survives — `restartPreview`, `BuilderPreview.restart`
- [x] Leaving the page (`pagehide`) archives the live preview session and blanks the pane — `archiveOnLeave: true`, `archiveWhenThePageLeaves`
- [x] A session created after Stop/reset is archived immediately — `BuilderPreview.open` `fresh()`
- [x] Stop before the socket opens hands the message back with no error shown — `BuilderPreview.cancel` (`stopped`)
- [x] Stop mid-turn sends a `cancel` frame — `BuilderPreview.cancel`
- [x] Reset mid-turn cancels before closing the socket — `BuilderPreview.reset`
- [x] Message never delivered (open failed / not connected "The preview is not connected.") removed from transcript and handed back to the composer — `BuilderPreview.send` `unsent`, `onHandBack` → `handBack('preview', …)`
- [x] Message refused before persist (nack, error naming this submit with `persisted:false`, or `daily_budget`/`max_session_tokens`/`rate_limit` kinds) taken back into the composer — `takeBack`, `PRE_PERSIST_KINDS`
- [x] Socket error: "The preview lost its connection." — `ws.onerror`
- [x] Socket closed with a card parked: card retired, "The preview lost its connection before you could answer — send your message again." — `ws.onclose`
- [x] Socket fails before open: "The preview could not connect." — `failOpen`
- [x] A `done` frame alone (stopped before first token) unlocks the composer — `ws.onmessage` `done`
- [x] Recipient mode: error copy drops "Your work is saved…" sentences — `preview` `readOnly`, `errorCopy` (`readOnly`)
- [x] Session POST failure without a kind: 401/403 "Chat is not enabled on your account — an admin grants it to your group."; else "Could not start a preview session (HTTP {status})." — `BuilderPreview.open` `fresh()`

#### Engine error copy (both panes; noun "The preview" / "The assistant")

- [x] `companion_access`: "This conversation is closed — you no longer have access, or chat was turned off." — `errorCopy`
- [x] `artifact*` kinds shown verbatim — `errorCopy`
- [x] Not configured: "{Noun} needs a chat engine, and none is configured on this instance — an admin sets one up. Your work is saved either way." — `errorCopy`
- [x] `chat_disabled`: "Web chat is off on this instance. Nobody can talk to agents here until an admin turns it on. Your work is saved either way." — `errorCopy`
- [x] `chat_access_denied`: "Web chat is granted per group and none of yours has it, so the preview cannot run. Ask an admin to add you to a group that has chat. Your work is saved." — `errorCopy`
- [x] `concurrency_cap`: "Too many conversations are open right now ({open} of {cap}). Close one in chat, or try the preview/it again in a moment." — `errorCopy`
- [x] `daily_budget`: "Today's chat spending limit is used up for your account on this instance. It resets at midnight UTC, or an admin can raise it." — `errorCopy`
- [x] `max_session_tokens`: "This conversation has reached its token budget, so it cannot take another turn. Start a new conversation to keep going, or an admin can raise the per-conversation budget." — `errorCopy`
- [x] `rate_limited`: "You are sending messages too quickly. Wait {n} second(s) and try again." / "…Wait a moment and try again." — `errorCopy`
- [x] `run_budget_exhausted`: "This run reached its run budget, so the agent was stopped. The agent's owner can raise the run budget in the agent's execution settings." — `errorCopy`
- [x] `rate_limit`: "You have sent too many messages this hour. Try again later." — `errorCopy`
- [x] Monthly budget: "This agent has used up its monthly token budget, so it cannot answer until the next month. The agent's owner can raise the monthly token cap in the agent's boundaries settings." — `errorCopy`
- [x] Provider 429/quota: "The model provider is rate-limiting requests. Try again in a minute." — `errorCopy`
- [x] `sender_limit` without kind: "This message was refused by a sending limit — the daily spend cap, this conversation’s token budget, or the hourly message rate. Try again later, or start a new conversation." — `errorCopy`
- [x] Runner not ready: "The chat engine did not start in time. The first session on an instance is the slow one (it fetches the sandbox), so trying again usually works — if it keeps failing, an admin should check the chat engine." — `errorCopy`
- [x] Unreachable / 502 / 503: "The instance is restarting or temporarily unavailable — try the preview/it again in a minute." — `errorCopy`
- [x] Fallback "{Noun} could not answer: {detail} ({kind})" with JSON `detail`/`message`/`error` unwrapped; empty "{Noun} could not answer, and the engine gave no reason." — `errorCopy`, `unwrapDetail`
- [x] A `daily_budget` error fires `agnes:daily-limit-reached`; the page marks the daily limit reached and redraws Boundaries — `ws.onmessage` `error`, `agents.html` listener → `redrawBoundaries`

### Question and approval cards (both panes)

#### Question (AskUserQuestion)

- [x] Card group (aria "The assistant has a question"), optional header, question text, option buttons with descriptions (`aria-pressed`) — `BuilderShell.question` (decided: chat's `QuestionDecisionView` on the design system's `QuestionBlock`, so the builder and chat show one question card; the preview names the agent instead of "The assistant")
- [x] Single-select toggles one option and clears "Other"; multi-select toggles each — `BuilderShell.pickOption`
- [x] "Other…" free-text input (max 2000) per question — `BuilderShell.question` (`data-ag-qother`)
- [x] "Answer" submits (only when at least one answer); "Skip" dismisses — `data-ag-qsubmit` / `data-ag-qdismiss`, `BuilderShell.questionAnswers`, `answerQuestion`
- [x] Card clears on answer; refused answer reopens it with the reason (`role="alert"`) — `answerQuestion`, `reopenAnswered`, `question_answer_refused`
- [x] A card replaces the busy row while parked — `convHtml`, `BuilderShell.previewPane`
- [x] Frame with no questions is not drawn — `ws.onmessage` `question_request`

#### Approval

- [x] Plan approval: "Start working from this plan?", plan text, buttons "Approve plan" / "Keep planning" — `BuilderShell.approval`, `ArtifactApprovalPreview.buttons` (decided: chat's `ApprovalDecisionView`, the same card chat shows)
- [x] Bash: "Run this command?", command block, "Run" / "Don't run" — `BuilderShell.approval`
- [x] Other tool: "Allow the assistant to use “{tool}”?" (MCP prefix stripped), reason text, "Allow" / "Deny"; no tool "Allow the assistant to continue?" — `BuilderShell.approval`, `plainTool`
- [x] Artifact tool with server `preview`: readable sentence as the question, readable body, raw command under "Technical details" — `approvalPreview`, `approval_preview.js` `render`
- [x] Destructive verbs get a danger button (Move to trash, Delete forever, Delete version, Delete comment, Delete decision, Delete channel) — `approval_preview.js` `BUTTONS`
- [x] Verb pairs: Post comment/Don't post, Post reply/Don't post, Publish version/Don't publish, Publish/Don't publish, Share/Don't share, Stop sharing/Keep sharing, Set password/Don't set, Replace link/Keep link, Restore/Leave in trash, Apply changes/Don't change, Connect/Don't connect, Disconnect/Keep connected — `approval_preview.js` `BUTTONS`
- [x] Decision sends `approval_decision` allow/deny and clears the card — `decideApproval`, `data-ag-approve`

#### Readable approval body (approval_preview.js, brand "The assistant")

- [x] Sentence "The assistant wants to {comment on a passage|post a comment|reply|publish version N} on/of {title link|an artifact you cannot open}…" — `sentence` (decided: chat's `ApprovalPreviewBody`)
- [x] Version notes: "(readers keep seeing pinned version N)" / "(replacing version N)", "Built on version X; the current version is Y.", "Publishes only if … is still the latest; otherwise the write is refused." — `sentence`, `baseNote`, `requireHeadNote`
- [x] Refusal "This {comment|reply|version} will be refused: …." / action "This request will fail even if you allow it: …. Deny it and ask The assistant again." — `refusal`, `describeAction`
- [x] Size line "The new version's page is …; the current one's is …. Its Markdown source is …" — `changeSummary`
- [x] Live-data, report-actions, design system, content system, writing style, listing, extras ("Also sets …"), ignored ("Ignored: …") lines — `liveDataNote`, `actionsNote`, `designSystemNote`, `contentSystemNote`, `writingStyleNote`, `listing`, `extras`, `ignored`
- [x] Query blocks (name, description, "Up to N rows", SQL) with truncation notes — `renderQueries`
- [x] Truncation notices ("… is longer than shown here; the remaining N characters are not shown and cannot be inspected on this card.") — `cutNotice`, `fieldNotice`
- [x] Link "Open current version" / "Open the artifact" (new tab) — `renderLink`
- [x] Action previews: headline, sentence, warnings, facts list, notes, document excerpt, link — `describeAction`, `renderAction`
- [x] Every string a text node; only the body goes through `AgnesMarkdown` — `render`, `renderBody`

### Recipient read-only (shell parts)

- [x] A recipient (shared agent, not editor) gets the About view instead of the builder: same head with "← All agents", avatar, title + status pill — `renderAbout`, `isRecipient`
- [x] Recipient can open an inline preview (toggle `data-ag-abt-preview`); closing it restarts (archives) the session; opening focuses the composer — `renderAbout` click handler
- [x] Recipient preview never saves; it re-reads the agent first — `preview` `resolveSlug` (`!mayEdit`)

## Slice 5 — schedules, standing instructions, instruction history, channels

### Standing instructions (messages in range)

- [x] Error copy: "You have reached the limit of instructions for this agent. Remove one first.", "Your instructions for this agent are as long as they can be. Shorten or remove one first.", "Write the instruction first.", "That instruction is too long. Shorten it.", "That instruction no longer exists.", "That change could not be found.", "It changed again since, so it was left as it is.", "That change was already undone.", "Only the agent’s owner can share instructions.", "It changed since you opened it, so your edit was not saved.", "Standing instructions are switched off." — `STANDING_MESSAGES`

### Schedules (state in range)

- [x] Schedules per open agent, latest-request-wins generation token; error states disabled / error (decided: one React Query per agent slug, so a stale answer lands in its own cache entry) — `schedules`, `schedulesErr`, `schedGen`
- [x] New schedule form defaults (enabled, no skill, local time zone when runs are available) — `blankSchedForm`, `newScheduleZone`

### Schedules

#### Loading and states

- [x] Rows loaded from `GET /api/v1/agents/{slug}/schedules`; a stale response from an earlier agent is dropped — `loadSchedules`, `schedGen`
- [x] Shared (not owned) agent: no request, empty list — `loadSchedules` (`ownership.kind === 'shared'`)
- [x] `runs_available: false` hides Run now on every row — `loadSchedules`, `schedRunsAvailable`
- [x] New agent: the template's suggested schedule, or "Save the draft first, then add schedules here." — `schedulesBody`, `templateScheduleHtml`
- [x] No slug: error note "This agent has no address yet — reload the page and try again." — `schedulesBody`
- [x] 403 (agents disabled): "Scheduled runs are turned off on this instance (agents are disabled) — ask an admin to enable them." — `schedulesBody`, `schedulesErr === 'disabled'`
- [x] Other load failure: "Could not load this agent's schedules right now — try reloading the page." — `schedulesBody`
- [x] Loading text "Loading schedules…" — `schedulesBody`
- [x] Draft note "This agent is still a draft, so nothing here runs yet. Mark it **Ready** at the top and its schedules start on their own cadence." — `schedulesBody`
- [x] Footer note "Each run sends the prompt as a fresh background job, on your identity and the agent's usual scope. Results land in its job history and webhooks." — `schedulesBody`

#### Summary

- [x] Summary values "Off for this instance", "…" (loading), "1 suggested" / "None yet" (new agent), "None yet", "N · none run while draft", "N running · M paused" — `scheduleSummary`
- [x] Toggle/delete refresh only rows and the summary, never the form being typed in (decided: React re-renders the rows without touching the form state) — `refreshSchedulesRows`

#### Rows

- [x] Empty list: "No scheduled runs yet. Add one below to run this agent on its own." — `scheduleRows`
- [x] Row: name, cadence in words (with "Paused · " prefix when paused) or raw cadence in `<code>` with "Paused" label, prompt line with full prompt on hover — `scheduleRows`
- [x] Cadence label tooltip: raw expression plus " · times in {tz}" or " · times in your time zone ({zone})" — `scheduleRows`
- [x] Paused row styled off (decided: the paused name is in secondary ink) — `.ag-row--sch-off`
- [x] Dispatch badge when there is no `last_run`: "Still queued" (stuck, tooltip about no worker picking up agent_response jobs), "Could not queue" (failed, "The last due tick could not queue a run — check the server logs."), "Queued" / run-status label (decided: `StatusMark` words: stuck, failed, running "Queued") — `schedStatusBadge`
- [x] Last-run line: run status mark, "just now" / "Nm ago" / "Nh ago" / "Nd ago", "· N need(s) you", "· History →" linking `/agents/schedules#schedule-{id}` (decided: `StatusMark` from `runStatus`, `relativeAgo` (D35); History opens the agent panel on that schedule (`/agents?open=…&schedule=…`), D38: there is no Schedules page) — `scheduleLastHtml`, `agoText`
- [x] No outcome yet: "No outcome recorded yet · History →"; never ran: "Hasn't run yet — its first run is the next time on its cadence" (decided: History links to the agent panel, as above) — `scheduleLastHtml`
- [x] Row actions: "Run now" (tooltip "Run it once now, to test it. The next scheduled run is not moved."), "Edit" (`aria-pressed` while editing that row), "Pause"/"Resume", "Delete" (decided: `RowActions`; the edited row's Edit is drawn primary instead of `aria-pressed`) — `scheduleRows`, `data-ag-sch-run/edit/toggle/del`

#### Add / edit form

- [x] Heading "Add a scheduled run" or "Edit “{name}”" — `scheduleFormHtml`
- [x] Name field "Name — unique per agent", placeholder "e.g. Morning briefing", max 64 (decided: the hint is the field help) — `scheduleFormHtml`
- [x] "How often in your time zone ({zone})" with the cadence editor — `scheduleFormHtml`, `[data-ag-cad-block]`
- [x] Skill select "Skill — optional; picking one drafts the prompt for you" (decided: design-system `Select`) — `scheduleFormHtml`, `#ag-sch-skill`
- [x] "Its last run asked: “…”" note with "Answer it in the prompt, so the next run doesn't need to ask. The question stops asking for you once a run succeeds." when editing a schedule whose last run needs input and is unacknowledged (decided: a warn `Note`) — `askedHtml`
- [x] Prompt textarea "Prompt — what the agent is asked on every run", placeholder "e.g. Prepare the morning briefing from the latest data." (decided: the hint is the field help) — `scheduleFormHtml`
- [x] "Paused" checkbox — `scheduleFormHtml`, `[data-ag-sch-paused]`
- [x] Inline error slot (decided: a danger `Note` with role alert) — `[data-sch-err]`, `setSchedErr`
- [x] Edit mode buttons "Update schedule" (disabled while busy) and "Cancel", fine print "A changed cadence counts from now — the next run is its next tick, never an immediate one." — `scheduleFormHtml`
- [x] Add mode button "Add schedule", or disabled "Limit reached (20)" at 20 schedules; fine print "A new schedule doesn't fire immediately — its first run is the next cadence tick." — `scheduleFormHtml`
- [x] Blank form reset after load when runs are available and nothing typed — `loadSchedules`, `blankSchedForm`
- [x] Error mapping: invalid_name, invalid_schedule, invalid_timezone, invalid_prompt, invalid_enabled, schedule_name_taken, schedule_limit ("This agent already has the maximum of 20 schedules — delete one first."), agent_not_found; else server message or "Could not save the schedule — try again." — `SCHED_ERR`, `schedErrorMessage`

#### Cadence editor

- [x] Kind select (aria "How often"): Every day, Weekdays, Selected days, Monthly, Every few hours, Custom (decided: design-system `Select`; the shared `CadenceEditor` pattern) — `cadenceHtml`
- [x] Every few hours: "every [1–23] hour(s)" (decided: design-system `NumberInput`) — `cadenceHtml`
- [x] Monthly: "on day [1–28]" (decided: design-system `NumberInput`) — `cadenceHtml`
- [x] Time input "at [HH:MM] ({zone})", aria "Time of day, your time" (decided: design-system `TimeInput`) — `cadenceHtml`
- [x] Selected days: Mon…Sun chips with `aria-pressed`, group "Days of the week" (decided: a multiple `ToggleGroup`, which sets `aria-pressed`) — `cadenceHtml`, `toggleCadenceDay`
- [x] Custom: free text cadence, placeholder "e.g. cron 0 7 1 * *", hint listing formats `every 30m` / `every 2h` · `daily 07:00` · `cron 0 7 * * 1-5`, "Custom times are in {tz}" or "UTC" — `cadenceHtml`
- [x] Live preview "{words} ({zone}). Saved as HH:MM UTC." plus DST warning "Schedules run on UTC, so after a daylight-saving change it runs an hour earlier or later on your clock. Edit it to move it back." — `cadencePreview`, `zoneHasDst`
- [x] With a schedule time zone: "{words} ({tz}). It keeps this time after daylight-saving changes." — `cadencePreview`
- [x] Problems: "Pick at least one day.", "Pick a day from 1 to 28, so it runs every month.", "At this time the run falls on another day of the month in UTC, where schedules run. Pick a different time, or use Custom." — `cadenceProblem`
- [x] Local time converted to UTC expression (`every Nh`, `daily HH:MM`, `cron m h * * dow`, `cron m h dom * *`), days shifted across midnight; all seven days collapse to daily — `composeCadence`, `toUtcClock`
- [x] Existing expression parsed back to the editor in local time; anything that doesn't round-trip opens as Custom — `parseCadence`
- [x] Cadence words in rows: "Every hour"/"Every N hours", "Every day at H:MM", "Weekdays at …", "Mondays, Tuesdays and Fridays at …", "Monthly on the 1st at …"; time zone appended when set (decided: times in the reader's clock format via `clock` (D35), e.g. "9:00 AM") — `cadenceWords`, `scheduleCadenceText`
- [x] Server `schedule_label` in UTC rewritten to local times with "(next day your time)" / "(previous day your time)" (decided: same, in the reader's clock format) — `localLabel`
- [x] Changing kind or committing redraws the block and keeps focus on the edited control or day chip; typing only updates the preview (decided: React keeps focus on the control; the preview updates as you type) — `onCadenceControl`, `syncCadence`

#### Skill dropdown

- [x] Skills fetched once per page from `GET /api/v2/marketplace/skills`; failure leaves an empty list (decided: one React Query with `staleTime: Infinity`) — `loadSkills`
- [x] Options "No skill — write the prompt yourself", "Loading skills…" (disabled) while loading, "{skill} — {plugin}" — `skillOptionsHtml`
- [x] Groups "From this agent's plugins" and "Other skills you can access" when the agent has picked plugins; flat list otherwise (decided: `Select` item groups) — `skillSplitFor`, `skillOptionsHtml`
- [x] Picking a skill drafts the prompt "Run the {label} skill: {description}" / "Run the {label} skill." — `skillPromptFor`
- [x] Design-system dropdown mirrors the native select with non-interactive group headers, menu label "Skill" (decided: design-system `Select` with labelled groups) — `syncSkillDropdown`, `skillOptionLi`, `refreshSkillSelect`

### Standing instructions

#### Section and summary

- [x] Section "Your standing instructions", subtitle "how it works for you", lede "What this agent does for you every time. Only you can see your own; the agent follows them in your chats and runs." (decided: the lede is the section's first line; no "how it works for you" note, `BuilderSection` has no note slot) — `standingSectionHtml`, `section('standing', …)`
- [x] Section shown only when the switch is on (`#ag-standing-config` present) (decided: `switches.standing_instructions` from page context) — `STANDING_ON`, `loadStanding`
- [x] Section summary: "…" while loading, "" on failure, "N instruction(s)" or "None yet" — `standingSummary`, `[data-sec="standing"] .ag-sec-sum`
- [x] Section inserted after Identity once a new agent is first saved (not for a new agent or a recipient), section numbers renumbered (decided: the first save navigates to `?open=<id>`, which renders the section in place) — `addStandingSectionAfterFirstSave`
- [x] Recipient About view shows "Your standing instructions" with "What this agent does for you every time. Only you can see your own." — `standingAboutHtml`, `renderAbout`
- [x] Stale load results ignored after switching agent (generation counter) (decided: one React Query per agent) — `loadStanding`, `standingGen`, `resetStanding`

#### Load and error states

- [x] Loading text "Loading your instructions…" — `standingBodyHtml`
- [x] Load failure "Your instructions could not be loaded." with "Try again" (decided: shared `StandingInstructions`: the mapped failure with "Try again") — `standingBodyHtml`, `standingAct('reload')`
- [x] Mutation error note (role=status) mapped from error code (decided: shared `StandingInstructions` reports mutation errors as error toasts) — `standingBodyHtml`, `standingErrorText`, `STANDING_MESSAGES`
- [x] Error copy: too_many_instructions "You have reached the limit of instructions for this agent. Remove one first." — `STANDING_MESSAGES`
- [x] Error copy: instructions_too_long "Your instructions for this agent are as long as they can be. Shorten or remove one first." — `STANDING_MESSAGES`
- [x] Error copy: instruction_empty "Write the instruction first." — `STANDING_MESSAGES`
- [x] Error copy: instruction_too_long "That instruction is too long. Shorten it." — `STANDING_MESSAGES`
- [x] Error copy: instruction_not_found "That instruction no longer exists." — `STANDING_MESSAGES`
- [x] Error copy: revision_not_found "That change could not be found." — `STANDING_MESSAGES`
- [x] Error copy: undo_superseded "It changed again since, so it was left as it is." — `STANDING_MESSAGES`
- [x] Error copy: already_undone "That change was already undone." — `STANDING_MESSAGES`
- [x] Error copy: only_the_agent_owner_shares "Only the agent’s owner can share instructions." — `STANDING_MESSAGES`
- [x] Error copy: revision_superseded "It changed since you opened it, so your edit was not saved." — `STANDING_MESSAGES`
- [x] Error copy: standing_instructions_disabled "Standing instructions are switched off." — `STANDING_MESSAGES`
- [x] Fallback error "Something went wrong. Try again." — `standingErrorText`
- [x] Every mutation disables all row buttons while busy, then re-fetches the list — `standingMutate`

#### List, search and rows

- [x] Empty state "No standing instructions yet. Say one in a chat with this agent, or add it below." (decided: shared `StandingInstructions` says "No standing instructions yet." under the Add field) — `standingRowsHtml`
- [x] Search box "Search instructions…" (aria "Search instructions") only when more than 6 instructions; count "N of M" (decided: shared `LongList` quick filter from `QUICK_FILTER_THRESHOLD`) — `standingBodyHtml`, `STANDING_FILTER_FROM`, `[data-ag-standing-search]`
- [x] Search ignores case and diacritics, every term must match; the row being edited always stays visible (decided: `matchesAllTerms`; editing happens in a dialog, so no row has to stay visible) — `standingNormalize`, `standingShown`
- [x] No-match text "Nothing matches your search." — `standingRowsHtml`
- [x] Search rerenders only rows and count (keeps caret) — `input` handler `[data-ag-standing-search]`
- [x] Row shows instruction text, Edit and Remove (decided: `FactList` rows with `RowActions`) — `standingRowHtml`
- [x] Owner sharing line "Shared with everyone who uses this agent." / outdated "Shared with everyone who uses this agent, in an earlier wording. Share again to update it." (decided: shared `StandingInstructions`: "Shared in its earlier wording. Share again to update it." for the outdated case) — `standingRowHtml`
- [x] Owner buttons: "Share" (unshared), "Share again" (outdated) and "Unshare" (shared) (decided: "Stop sharing" instead of "Unshare", the word the agent panel uses) — `standingRowHtml`, `standingAct('share'|'unshare')`

#### Add, edit, remove, undo

- [x] Add field "Add an instruction — something this agent should always do for you", placeholder "e.g. Answer in Czech.", maxlength 4000, "Add instruction" button; empty text ignored; field clears on success (decided: shared `StandingInstructions` wording and placeholder; the server enforces the length) — `standingBodyHtml`, `standingAct('add')`
- [x] Limits line "N of M instructions · X of Y characters used." — `standingBodyHtml`
- [x] Edit opens inline textarea "Instruction" (maxlength 4000), focuses it, "Update instruction" + "Cancel" (decided: shared `StandingInstructions` edits in a dialog ("Edit instruction", "Save changes")) — `standingRowHtml`, `standingAct('edit'|'cancel')`
- [x] Save sends `expected_revision_id`; empty text ignored — `standingAct('save')`
- [x] Save conflict (revision_superseded) shows inline error with "Reload" button ("Reloading…" while busy) (decided: in the edit dialog) — `standingRowHtml`, `standingAct('reload-edit')`
- [x] Reload after conflict loads latest text and shows "Your unsaved text: …" — `standingAct('reload-edit')`, `editUnsaved`
- [x] Save on deleted instruction closes the editor and shows the page-level error (decided: as an error toast) — `standingAct('save')` onFail
- [x] Remove deletes immediately and shows "Removed." with "Undo" (decided: toast "Instruction removed." with Undo) — `standingAct('remove')`, `standingBodyHtml`
- [x] Undo restores via revision undo; undo note cleared on success or failure (decided: toast "Change undone." or the error) — `standingAct('undo')`

#### Shared by the owner

- [x] Heading "Shared by the owner", text "The owner shared these with everyone who uses this agent. Yours win when they disagree.", read-only rows (decided: shared rows listed with the heading and text, added to `StandingInstructions`) — `standingBodyHtml`, `shared_with_you`

### Schedules

#### Rows

- [x] Enable/disable toggle (button disabled while saving), keeps last-run outcome; error toast "Could not update the schedule: …" — `toggleSchedule`, `withOutcome`
- [x] Delete with confirm "Delete schedule "{name}"? Future runs stop; already-queued runs are unaffected."; error toast "Could not delete the schedule: …"; re-arms "Add schedule" under 20 (decided: `ConfirmAction` "Delete schedule “{name}”?" instead of `window.confirm`) — `deleteSchedule`
- [x] Run now: "Running…" until the run ends, polls every 3 s (200 tries) (decided: `followRun`) — `runScheduleNow`
- [x] Run now toasts: "{name} is already running." (409), "Run now needs run history, which this deployment doesn’t keep. Ask an admin." (501), "Couldn’t start {name} — try again.", "{name} succeeded.", "{name} {status}: {error}" (decided: `runNowFailure` / `runOutcomeMessage`) — `runScheduleNow`
- [x] Run now refreshes schedules and the rail attention badge — `runScheduleNow`, `runStatus.refreshAttentionCount`
- [x] Stale responses dropped after agent switch — `schedGen`, `toggleSchedule`, `deleteSchedule`

#### Form

- [x] Edit fills the add form with the schedule — `startScheduleEdit`, `[data-ag-sch-edit]`, `focusScheduleForm`
- [x] Save sends only changed fields, toast "Schedule saved."; no change closes the form — `saveScheduleEdit`
- [x] Create: POST with optional timezone, fresh form after — `createSchedule`
- [x] Validation "Name, cadence and prompt are all required." or cadence problem / "Pick when it runs." — `createSchedule`, `saveScheduleEdit`, `cadenceProblem`, `setSchedErr`
- [x] Server errors shown in the form — `schedFetch`, `schedErrorMessage`
- [x] Cancel resets the form — `[data-ag-sch-cancel]`
- [x] Skill pick fills the prompt from the skill — change `[data-ag-sch-skill]`, `skillPromptFor`
- [x] "Paused" checkbox — change `[data-ag-sch-paused]`
- [x] Cadence controls and day chips — `onCadenceControl`, `[data-ag-cad]`, `toggleCadenceDay`, `[data-ag-cad-day]`
- [x] Form typing doesn't rerender (keeps caret) — input `[data-ag-sch-field]` (decided: controlled React fields keep the caret)
- [x] Focus the form's Name (or Prompt) with scroll, reapplied at 400/1200 ms while nothing has focus; respects reduced motion — `focusScheduleForm`
- [x] Focus Instructions field to the end, same reapply — `focusInstructions`

### Team channels (`agents_channels.js`)

- [x] Section shown only to the owner (`a.mine`) of a saved agent, never on a new agent; hidden entirely on 404/501 — `sectionsHtml`, `open`, `load` (React: also not rendered, so not requested, while the page context's `switches.chat_channels` is off)
- [x] Starts collapsed; closed for recipients and on builder close — `openBuilder` (`agents.html`)
- [x] Title "Team channels", note "where it works with a team", sub "Let teams seat this agent in shared channels and see where it already sits." — `sectionsHtml`
- [x] Summary "…" / "Unavailable" / "Off" / "On · {n} channel(s)" / "On" — `summary`
- [x] Loading "Loading…" — `body`
- [x] Checkbox "Allow this agent in team channels" (disabled while busy) with hint "Allowing it lets a team seat this agent in a shared channel, where it answers on its members’ budgets. Turning it off stops the agent in every channel at once." (decided: design-system `Checkbox` with field help) — `body`
- [x] Channel list of the viewer's channels linking to `/chat?channel={id}` — `channelsHtml`
- [x] "And {n} more channel(s) you are not a member of." / "It sits in {n} channel(s) you are not a member of." / "It is not in any channel yet." — `channelsHtml`
- [x] "New channel with this agent" button → `/channels/new?agent={id}` when allowed — `body`
- [x] Turning off with channels: `window.confirm` "Turning this off stops the agent in {n} channel(s) at once, and any answer it is working on is dropped. Continue?"; cancel reverts the checkbox (decided: `ConfirmAction` "Turn off team channels?" with the same text; Cancel leaves it on) — `setAllowed`
- [x] Toggle applies immediately (PUT), independent of header Save — `setAllowed`
- [x] Errors: "Only the agent’s owner can change this.", "This agent no longer exists.", 501 "This needs the Postgres app-state backend, which this instance does not run.", else "Something went wrong. Try again." — `errMsg`, `MESSAGES`

### Instruction history (`agents_instruction_history.js`)

- [x] Section rendered only when switch on (`#ag-instruction-history-config`), owner (`a.mine`), saved agent, not new; hidden on 404/409/501 — `enabled`, `sectionsHtml`, `load`
- [x] Starts collapsed; closed for recipients and on builder close — `openBuilder` (`agents.html`)
- [x] Title "Instruction history", note "earlier versions", sub "Every change to its instructions is kept. Restore an earlier version; the restore is saved as a new version too." — `sectionsHtml`
- [x] Summary "…" / "Unavailable" / "No versions yet" / "{n}[+] version(s)" — `summary`
- [x] Loading "Loading…"; empty "No versions yet. Each time its instructions change, the earlier version is kept here." — `body`
- [x] Reloads list when the agent's saved instructions text changes — `sectionsHtml`
- [x] Follows-artifact note "This agent follows an instruction artifact. These are the instructions it keeps as a fallback; to go back to earlier instructions, restore an earlier version of the artifact." — `followNote`
- [x] Follows-git note "This agent follows a file in the template repository. These are the instructions it keeps as a fallback; change the file to change what it follows." — `followNote`
- [x] Row: source label "Edited" / "Suggested change" / "Restored" / "Starting point" · relative time (title full datetime), "Current" badge, "by {name|someone|Agnes} · {n} character(s)", first preview line or "(empty)" (decided: `Timestamp` for the time (D28), a "Current" `Badge`) — `rowHtml`, `SOURCES`, `when`
- [x] "View" / "Hide" fetches full text into a `<pre>` (decided: `CodeBlock` instead of `<pre>`) — `toggle`
- [x] "Restore" / "Restoring…" only on non-current rows when instructions follow inline; disabled while any restore runs — `rowHtml`
- [x] Restore blocked with unsaved edits: "Save or discard your changes first, then restore." — `restore`, `hasUnsaved` hook
- [x] Restore confirm (`window.confirm`): "Restore this version? The agent follows it from the next conversation it starts. The current version stays in the history." (decided: `ConfirmAction` "Restore this version?") — `restore`
- [x] Restore success toast "Restored. The agent follows this version from its next conversation."; editor instructions + baseline updated if untouched, list reloaded (decided: the builder adopts the restored text as saved; restore is blocked while there are unsaved edits) — `restore`, `historyHooks.onRestored` (`agents.html`)
- [x] Has-more note "The latest 6 versions are shown. List older ones with agnes agent revisions list {slug}." — `body`
- [x] Errors: agent_not_owned, agent_not_found, revision_not_found ("That version no longer exists."), revision_already_current ("The agent already follows this version."), source_owned, instructions_follow_artifact, restore_needs_review ("This change came from a suggested change on a shared agent, so restoring it needs the owner’s and an admin’s approval."), else "Something went wrong. Try again." — `MESSAGES`, `errMsg`

### Schedules skill dropdown (ds_dropdown.js)

- [x] Skill select rendered as a design-system dropdown (aria "Skill"), groups "From this agent's plugins" / "From other plugins" as non-interactive headers (decided: design-system `Select` with labelled groups) — `syncSkillDropdown`, `skillOptionLi`, `dsDropdownInit`
- [x] Dropdown keyboard: ↓/↑ move, Enter/Space select, Escape closes; outside click closes (decided: Radix `Select` keyboard (arrows, Enter, Escape, typeahead)) — `ds_dropdown.js`
- [x] Optional search inside the menu ("Search…", "No matches", case/diacritic-insensitive) (decided: `Select` has no search box; the Jinja skill dropdown never turned it on) — `ds_dropdown.js` `buildSearch`, `foldText`
- [x] Dropdown rebuilt after every builder render (decided: React renders it from state) — `renderBuilder` → `syncSkillDropdown`

## Slice 6 — autonomy, boundaries, spending, voice, action policy

### Boundaries / spending limits

- [x] Section "Boundaries", note "limits it runs within", sub "Your admin sets one daily AI spend limit per person; the model and the monthly token cap are this agent's own settings." — `boundariesSection`, `AgentBoundaries.note/sub`
- [x] Summary: "Daily limit reached", "$X a day", "$X of $Y today", "N tokens a month", "No daily or monthly cap" or "No monthly cap" — `AgentBoundaries.summary`
- [x] Rows Model ("Workspace default"), Monthly tokens ("No cap"), Your daily AI spend ("No daily limit" / "$X a day" / "$X of $Y used today" / "Used up — resets at midnight UTC"), Data access "Your access, narrowed to what you attach above", Sensitive actions "Require confirmation" — `AgentBoundaries.body`
- [x] Daily-limit note "Everyone who chats here — with this agent, its preview, or anything else — has their own daily AI spend limit of $X, set by your admin. It resets at midnight UTC." plus "The amount used is as of when you opened this page." — `AgentBoundaries.body`
- [x] Note "This agent reaches only what you attached under Data & resources, within your permissions, and it loses that the moment you do. When a teammate runs it, a Slack mention included, it also stays within their own access." — `AgentBoundaries.body`
- [x] Scope warning listing policied tables ("only the N rows you can see" / "filtered by an access policy") and SharePoint collections — `AgentBoundaries.scopeWarning`
- [x] Limits come from server-rendered `#ag-limits-data` (decided: read from `daily_limit` in `GET /api/v1/agent-builder/page-context`) — `LIMITS`
- [x] Gate's `agnes:daily-limit-reached` event marks the limit reached and redraws Boundaries in place — `window` listener, `redrawBoundaries`
- [x] Redraw just after each UTC midnight and when the tab becomes visible again (only when a daily cap exists), so yesterday's figure never sticks — `scheduleMidnightRedraw`, `visibilitychange`
- [x] Redraw replaces only the summary text and the section body, never the header toggle or other sections (focus and caret kept) (decided: React updates only the changed text) — `redrawBoundaries`

### Autonomy sections (`agents_autonomy.js`)

#### Host wiring and permissions

- [x] Five sections render in order Triggers · Unattended approvals · Git access · Execution · Runs, inside "More settings", numbered after Schedules/Surfaces (and Standing instructions when on) (decided: numbered from `ConfigPane` `more(first)`; Schedules/Surfaces from slices 2 and 5 take the numbers before them when they land) — `AgentAutonomy.KEYS`, `sectionsHtml`, `cfgBodyHtml` (`agents.html`)
- [x] Sections render only for a saved agent with id and slug that is not shared with the viewer (`card.ownership.kind !== 'shared'`); a recipient never sees them — `appliesTo`, `openBuilder` recipient branch calls `AgentAutonomy.close()`
- [x] New unsaved agent: no sections; note "Triggers, approvals, credentials and run limits are here once you save the draft." — `cfgBodyHtml` (`agents.html`)
- [x] Spending section is slotted right after Execution when the spending switch is on (numbering shifts by one) — `sectionsHtml(..., {after:'execution', render})`, `cfgBodyHtml`
- [x] All five sections start collapsed on open — `openBuilder` (`collapsed[k] = true` for `AgentAutonomy.KEYS`)
- [x] All panels load in parallel on open; a response for a previously opened agent is dropped (generation token) (decided: one react-query per panel keyed by agent id, so an older agent's response never paints) — `open`, `live`, `gen`
- [x] Open after first save (draft → saved) re-opens the sections for the new agent — `createOnServer` → `AgentAutonomy.open` (`agents.html`)
- [x] "More settings" auto-opens once loads land when the agent is customized (any trigger, approval, credential, execution profile, or runtime = tools) — `customized`, `advancedCustomized`, `syncMoreOpen` (`agents.html`)
- [x] Each panel re-renders only its own body and header summary; typing elsewhere is never interrupted; form values survive a full builder re-render — `refresh`, `bodyOf`, `summaryOf`
- [x] Keyboard focus is kept on the same control across a panel re-render (restored by `data-aa-*` attribute + `data-aa-ctx`; retried when the control came back disabled) (decided: React keeps the same elements across updates, so focus never moves; no memo needed) — `focusMemo`, `focusRestore`, `refresh`
- [x] Builder closed or another agent opened drops all state (incl. revealed secrets) (decided: sections are keyed by agent id and unmount with it) — `close`

#### Shared load / error states

- [x] Load failure on DuckDB backend (501 / `requires_postgres_backend`): note "This section needs the Postgres app-state backend. This instance still runs the DuckDB one, so it is unavailable here — an admin can migrate it."; summary "Needs Postgres" — `loadErr`, `loadErrHtml`, `loadErrSummary`
- [x] Agents disabled (`agent_profiles_disabled`): "{Section} is turned off on this instance (agents are disabled) — ask an admin to enable them."; summary "Off for this instance" — `loadErrHtml`
- [x] No chat access (`chat_access_denied`): "Run history needs web chat access, and none of your groups has it — ask an admin."; summary "No chat access" — `loadErrHtml`
- [x] Other load failure: "Could not load {section} right now — try reloading the page." (error note) — `loadErrHtml`
- [x] Generic mutation error mapping, 501 → "This needs the Postgres app-state backend, which this instance does not run."; server message used when no mapped code; validation codes append server detail ("…: {message}") — `errMsg`, `MESSAGES`, `WITH_DETAIL`
- [x] Interactive-only error: "This can only be changed from an interactive login." — `MESSAGES.not_available_to_agent_session`
- [x] Danger confirms use `confirmModal` (danger, "Cancel"); without it the action is refused (decided: `ConfirmAction`) — `confirmDanger`

#### Chip list editor (repos, event filter, egress hosts)

- [x] Chips with "×" remove button (aria-label "Remove {value}"), text input with placeholder, "Add" button (decided: `ChipField`, design Badge pills with a remove button) — `chipEditor`
- [x] Add splits input on whitespace/commas, dedupes, clears draft, refocuses input — `addChip`
- [x] Enter in a chip input adds the chip (no form submit) — `keydown` listener
- [x] Pending chip draft is folded in automatically on save/create — `addChipSilently`

#### Copy to clipboard

- [x] Copy uses async clipboard on secure context; toast "Copied"; fallback select + execCommand: "Copied" or info toast "Selected — press Ctrl+C (⌘C) to copy" (ported: `CopyValue` copies through design `copyToClipboard`, async clipboard then select + `execCommand`, for shown and obtained values alike, so a plain-http instance copies too; when both fail an obtained value offers "Show it once" to copy by hand; audit row U6) — `copyText`

### Triggers (`agents_autonomy.js`)

#### Section chrome

- [x] Title "Triggers", note "when something happens", sub "Signed webhooks from another system — GitHub, Linear, a script — that start one unattended run each. Changes here apply right away." — `DEFS.triggers`
- [x] Summary "…" / "None yet" / "{on} of {n} on" — `summaryOf('triggers')`
- [x] Loading "Loading triggers…" — `triggersBody`
- [x] Instance flag off warning: "Inbound triggers are off on this instance: every fire URL answers 404 until an admin sets agents.inbound_triggers.enabled. New triggers cannot be created until then." — `triggersBody`, `CONFIG.inbound_triggers_enabled`
- [x] Empty "No triggers yet — add one below to let another system start this agent." — `triggersBody`
- [x] Footer note "Each delivery runs as you, like a scheduled run. The sender never gets the answer back — only a run id; you read the result under Runs." — `triggersBody`

#### Trigger rows

- [x] Row: name, verifier kind chip, "Events: {codes}" or "every event", "· {n}/hour", "Only when: {conditions}" when payload filter set — `triggerRow`, `conditionText`
- [x] "Last fired {ts} UTC · {status chip}" or "Has not fired yet"; disabled rows dimmed (decided: times through `formatTimestamp` (D28), not raw UTC) — `triggerRow`, `DELIVERY_TONE`
- [x] On/Off toggle "✓ On" / "Off" (aria-pressed) → PATCH enabled; error toast "Could not update the trigger: {msg}" (decided: the word beside a design `Switch`, as in the agent panel) — `toggleTrigger`
- [x] "Delete" → confirm "Delete trigger “{name}”?" / "Its fire URL answers 404 from now on. Runs it already started are unaffected." / "Delete trigger"; error toast "Could not delete the trigger: {msg}" — `deleteTrigger`
- [x] "Copy fire URL" (decided: the fire URL is a `CopyValue` field on the row) — `data-aa-copy-url`, `copyText`
- [x] "Rotate secret" → confirm "Rotate the secret of “{name}”?" / "The current secret stops verifying immediately — deliveries fail until the sender has the new one." / "Rotate secret"; reveals new secret; error toast "Could not rotate the secret: {msg}" — `rotateTrigger`
- [x] "Recent deliveries" / "Hide deliveries" (aria-expanded) loads last 20 — `toggleDeliveries`
- [x] Deliveries: "Loading deliveries…", "Could not load deliveries.", empty "Nothing has arrived yet (deliveries are kept 30 days).", table Received / Status / Delivery (16 chars) / Run (8 chars or "—") (decided: `ResultTable`, status as its word, times through `formatTimestamp`) — `deliveriesHtml`

#### Secret reveal (shown once)

- [x] Reveal box (role=status): "Signing secret for {name} — shown once", "Store it in the sender now. Agnes keeps it encrypted and will not show it again; rotate the secret if it is lost." — `revealedHtml`
- [x] Read-only secret field + "Copy secret"; read-only fire URL field + "Copy URL" — `revealedHtml`
- [x] "I have stored it" dismisses the reveal — `data-aa-reveal-done`
- [x] Secret is never logged/stored; dropped on Done or when another agent opens — module contract, `close`

#### Add a trigger form

- [x] Heading "Add a trigger" — `triggerFormHtml`
- [x] Name "— unique per agent", placeholder "e.g. pr-review", maxlength 64 — `triggerFormHtml`
- [x] Verifier select "— how a delivery proves it came from the sender": "Agnes signature (any script)", "GitHub webhook", "Linear webhook"; switching to agnes clears secret — `triggerFormHtml`, change listener
- [x] Signing secret (GitHub/Linear only) "— optional; the one you typed into GitHub|Linear", placeholder "Leave empty and Agnes generates one to paste there" — `triggerFormHtml`
- [x] Prompt template "— what the agent is asked on every delivery", placeholder "e.g. Review pull request {{ payload.pull_request.html_url }} and comment with findings.", hint "Jinja2, sandboxed. Variables: {{ payload... }} (the JSON body), {{ event }}, {{ delivery_id }}, {{ trigger }}. Every value is fenced as untrusted content before the agent sees it." — `triggerFormHtml`
- [x] Event filter chips "— empty accepts every event", verifier-specific placeholder ("e.g. Comment.create" / "e.g. pull_request.opened" / "e.g. ticket.created"), hint "An entry without a dot matches every action of that type (Comment matches Comment.create)." — `triggerFormHtml`
- [x] "Run only when" textarea "— one condition per line, all must hold; empty runs on every matching event", placeholder "e.g. data.labels[].name contains bot", ops hint (eq, ne, in, contains, not_contains, exists, missing; `[]` list path) — `triggerFormHtml`, `whenLines`
- [x] Rate limit "— deliveries per hour, 1–10000", default 60 — `triggerFormHtml`, `blankTrigForm`
- [x] "Enabled" checkbox, default on — `data-aa-trig-enabled`
- [x] Button "Add trigger" / "Creating…" / disabled "Limit reached (20)"; fine print "The signing secret is shown once, right after you add it." — `triggerFormHtml`
- [x] Client validation: "Name and prompt template are required."; bad rate → "Rate limit must be a whole number from 1 to 10000 per hour." — `createTrigger`
- [x] Create success: row appended, form reset, secret revealed; failure "Could not add the trigger — try again." or mapped code — `createTrigger`
- [x] Mapped errors: invalid_name, invalid_verifier ("Pick a verifier: agnes, github or linear."), invalid_prompt_template, invalid_event_filter, invalid_payload_filter, secret_not_allowed, invalid_secret ("A supplied secret must be 16–512 characters."), trigger_limit, trigger_name_taken, trigger_not_found, agent_not_found — `MESSAGES`

### Unattended approvals (`agents_autonomy.js`)

#### Section chrome

- [x] Title "Unattended approvals", note "what it may do alone", sub "A run nobody is watching cannot answer an approval card, so it is denied. Pre-approve the tools it may use without asking." — `DEFS.approvals`
- [x] Summary "…" / "{n} approved" / "Always asks", suffix " · not saved" when dirty — `summaryOf('approvals')`
- [x] Loading "Loading tools…"; empty "Nothing this agent can reach asks for approval." — `approvalsBody`

#### MCP source groups

- [x] One group per connected MCP source; source-wide toggle "All tools of this source" / "✓ All tools of this source" — `mcpGroupHtml`, `loadSources`
- [x] Per-tool toggle "Asks" / "✓ Without asking" / disabled "✓ Via source" (title "Covered by the source-wide approval"); aria-label "Run {tool} without asking in unattended runs" — `apprItemRow`
- [x] "Mutating" warn badge (title "Can change state") — `apprItemRow`

#### Approved block and Agnes tools

- [x] "Approved ({n})" block listing every approved key (tool, whole source "All tools of {source}", Agnes tool) with source meta and "✓ Without asking" toggle (aria-label "Stop running {label} without asking") — `apprApprovedBlock`
- [x] "Agnes tools" group with search "Search Agnes tools by name…" and live "{shown} of {total}" count; caret/focus kept while typing — `apprAgnesToolsHtml`, `refreshApprovalsSearch`
- [x] Tools bucketed into collapsible areas Agents · Semantic layer & metrics · Issues · Library, store & skills · Stack · Data apps · Other, meta "{n} tool(s) · {k} approved" (decided: design `Collapsible` per area) — `APPR_AREAS`, `apprAreaBlock`, `toggleApprArea`
- [x] Area pages 10 at a time, "Show more ({n} left)"; focus lands on first revealed row — `showMoreApprArea`
- [x] Search opens all matching areas; no match "Nothing matches “{query}”." — `apprAgnesToolsHtml`

#### Dirty, save, stale

- [x] Toggles change local working set only; foot "Not saved yet. Use Save at the top." + "Revert" — `toggleApproval`, `approvalsBody`, `data-aa-appr-revert`
- [x] Saved by the header Save (PUT tool-approvals); failure "Could not save the approvals — try again." in section — `saveApprovals`, `commit`, `pending`
- [x] Reload keeps unsaved working set when dirty — `loadApprovals`
- [x] Stale approvals note "{n} earlier approval(s) is/are for tools this agent can no longer reach. They stay inert and are kept unless you clear them." + "Clear them" — `approvalsBody`, `data-aa-appr-clear-stale`
- [x] Footer note "Approving never widens what the agent can reach — only whether an unattended run may use it without a card. A mutating MCP tool also needs an admin’s allow_mutating grant for this agent; without it the call is still refused." — `approvalsBody`

#### Deep link `&tool=`

- [x] `?open=<id>&tool=<name>` focuses that tool (matches label/key, tolerates `mcp__server__` prefix), narrows Agnes search to it, highlights and scrolls row into view (decided: the row is bold with a "The tool the run needed" badge) — `applyFocusTool`, `revealFocusedTool`, `open(o.focusTool)`, `wantTool` (`agents.html`)
- [x] Focus note before save: "A scheduled run was refused {tool} because nobody was there to approve it. Switch it to Without asking below, then press Save at the top." — `approvalsBody`
- [x] Focus note after save: "{tool} can now run without asking in unattended runs. The flagged run stays on the Schedules tab until you dismiss it or a later run succeeds." (link `/agents/schedules?show=attention`) — `approvalsBody`
- [x] Unknown tool: "This agent can’t use {tool}: none of its connections offers it, or an admin hasn’t allowed it yet, so it isn’t in this list. Ask an admin to add or allow it." — `approvalsBody`

### Git access / credentials (`agents_autonomy.js`)

- [x] Title "Git access", note "which repositories it may clone and push", sub "A GitHub token the agent clones and pushes with, limited to the repositories you list. Without one it has no git access at all. A token is stored the moment you add it." — `DEFS.credentials`
- [x] Summary "…" / "{n} held" / "None" — `summaryOf('credentials')`
- [x] Loading "Loading credentials…"; empty "No token — this agent cannot reach any repository." — `credentialsBody`
- [x] Row: label/ref, kind chip "Git host"/"MCP source", "Repositories: {codes}", "Updated {ts} UTC[ by you]" — `credRow`
- [x] "Replace" / "Cancel" toggles inline form: "New value — replaces the stored one" (password), "Allowed repositories — owner/repo or owner/*" chips, hint "Changing the repositories needs the token again — the stored one is never read back.", button "Replace token" / "Replacing…" — `toggleReplace`, `replaceFormHtml`, `saveReplace`
- [x] Replace validation "Paste the credential value." / "Keep at least one repository."; success toast "Credential replaced"; failure "Could not replace the credential — try again." (value cleared) — `saveReplace`
- [x] "Remove" → confirm "Remove the token for “{label}”?" / "The stored token is deleted. From the next run the agent cannot clone or push these repositories." / "Remove token"; error toast "Could not remove the credential: {msg}" — `removeCredential`
- [x] Add form "Add a git token": Host select (github.com only); hint "This agent already holds a github.com token — use Replace above to change it."; "Allowed repositories — owner/repo or owner/*; at least one" chips (placeholder "e.g. acme/api"); "Token — write-only" placeholder "A fine-grained token for these repositories"; button "Store token" / "Saving…" — `credFormHtml`
- [x] Add validation "Paste the credential value." / "Add at least one repository the token may be used for."; success toast "Credential stored" and reload; failure "Could not store the credential — try again." (value cleared) — `saveNewCredential`
- [x] Footer note "Values are write-only: stored encrypted, never shown again, not even to you. Remove it and the agent loses access to those repositories." — `credentialsBody`
- [x] Mapped errors: mcp_source_not_found, oauth_source_not_supported, source_auth_method_not_supported, source_not_in_agent_scope, unknown_git_host, value_required, value_too_long ("…16 KiB at most."), vault_key_not_configured, vault_key_invalid, credential_not_found — `MESSAGES`

### Execution (`agents_autonomy.js`)

- [x] Title "Execution"; note "where its runs execute and how they are bounded" (tools runtime on) or "how its runs are bounded"; sub "Runtime, sandbox image, extra network egress for workflow steps and per-run limits — always inside the bounds your admin sets." (or "Sandbox image, …") — `DEFS.execution`, `CONFIG.tools_runtime`
- [x] Summary "…" / "Tools only" / "Customized" / "Defaults", suffix " · not saved" — `summaryOf('execution')`
- [x] Loading "Loading execution settings…" — `executionBody`
- [x] Runtime select "— unattended runs": "Sandbox (shell and files)" / "Tools only (no sandbox)" with hint per choice — `runtimeField`
- [x] Tools runtime off but agent set to tools: read-only "Sandbox" + "It is set to tools only, which is off on this instance, so its unattended runs use a sandbox." — `runtimeField`
- [x] Sandbox template select ("Default image" + admin-allowed), or read-only "Default image" + "Your admin has not allowed any other template." — `executionBody`
- [x] Extra egress hosts "— workflow steps only" chips ("e.g. api.github.com") with "A workflow step of this agent may reach only these hosts. Each host must match one your admin allows: {hosts}", or read-only "None" + "Your admin allows no extra egress." — `executionBody`
- [x] Numeric fields "Max turns per message", "Tool timeout" (seconds, hint varies with tools runtime), "Run budget" (USD, hint "Per session: a scheduled or triggered run is one session; a chat shares it across its messages."), each "— at most {ceiling}", placeholder "Instance default" — `executionBody`
- [x] Admin-tightened warning "Your admin has tightened the bounds since this was saved. Runs get: {diffs}." — `effectiveHtml`
- [x] Foot: "Not saved yet. Use Save at the top.", "Reset to defaults", "Revert" (disabled while busy); live-updated while typing — `execFootHtml`, `syncExecFoot`
- [x] Saved by the header Save: validation "{Field} must be a positive whole number|number, or empty for the default."; PUT execution-profile then PUT agent runtime; errors "Could not save the execution settings — try again." / "The limits were saved, but the runtime could not be changed — try again."; tools_runtime_unavailable mapped — `saveExecution`, `saveRuntime`, `commit`

### Runs (`agents_autonomy.js`)

- [x] Title "Runs", note "what it did", sub "Every run of this agent, whatever started it — newest first." — `DEFS.runs`
- [x] Summary "…" / "None yet" / "{n} need(s) you" / "{n}[+] recent" — `summaryOf('runs')`
- [x] Loading "Loading runs…"; empty "No runs yet. Schedules, triggers, the agent API and chat all land here." — `runsBody`
- [x] "Refresh" reloads first page (resets details/cancel state) — `data-aa-runs-refresh`
- [x] "Show older runs" / "Loading…" cursor paging (20 per page); failure "Could not load older runs. Try again." keeps rows — `loadRuns`
- [x] Row: status mark, "Needs you" chip (asks_owner), "Stopped"/"Stop requested" chips, summary, error "{code}: {message}", attention reason, meta trigger kind · started · duration · cost (decided: `StatusMark` words from `statusWords.ts`; rows are `BuilderItem`) — `runRow`, `fmtTs`, `fmtDuration`, `fmtCost`
- [x] "Cleared by a later run" muted label — `runRow`
- [x] "Dismiss" (title "Stop this run asking for attention. It keeps its status.") → acknowledge, refresh rail badge count; failure button text "Couldn’t dismiss — try again" (decided: refreshes the agents index the header reads; the React rail reads its own count) — `dismissRun`
- [x] "Cancel run" / "Stopping…" → confirm "Request a stop of this run?" / cancel note / "Request stop"; result headlines ("Stopped — it had not started, so nothing ran.", "Already stopped.", "Already finished — it ended on its own before the stop.", "Finished without confirmed completion — stop requested…", "Stop requested — it was already running…") and "Purchases: paid … · signed, not yet settled … · reserved … · refused …"; error "Could not request the stop — try again." — `cancelRun`, `cancelHeadline`, `cancelResultHtml`
- [x] "Transcript" link to `/chat?session={id}` — `runRow`
- [x] "Details" / "Hide": "Loading…", "Could not load this run.", Outcome (kind · result, URL, recorded ts) or "None reported", Prompt — `toggleRunDetail`, `runDetailHtml`

### Save integration (`agents.html` ↔ autonomy)

- [x] Unsaved approvals/execution count as dirty work (header Save enabled, leave guard) — `sectionWork`, `hasUnsaved`, `AgentAutonomy.pending`
- [x] Header Save commits approvals then execution after the agent save; a failed section is expanded, More opened, scrolled to, and toast "Saved everything except {sections}. The section shows why." / "{section} wasn’t saved. The section shows why." — `saveAll` path, `AgentAutonomy.commit` (`agents.html`)

### Section placement and ordering

#### Where these sections sit in the builder

- [x] Spending, Instructions from artifact, Voice calls, Action policy and Boundaries all render inside the collapsed "More settings" `<details>`, never in the core sections — `cfgBodyHtml` (`agents.html`), `[data-ag-more]`
- [x] Owner's Spending section is inserted by AgentAutonomy right after its `execution` section (numbered in that run) — `cfgBodyHtml` → `AgentAutonomy.sectionsHtml(..., {after: 'execution', render})`
- [x] Recipient (shared agent) Spending section is rendered on its own after the autonomy block when autonomy renders nothing and the agent's ownership is `shared` — `cfgBodyHtml` `sharedSpendingHtml`
- [x] Section numbers continue in order: autonomy (+spending) → Voice (instructions, voice) → Action policy → Channels → Instruction history → Boundaries last — `cfgBodyHtml` `voiceNo` arithmetic
- [x] New (unsaved) agent: no Spending, Instructions-from-artifact, Voice calls or Action policy section; Boundaries still shows — `sectionHtml`/`sectionsHtml` `isNew` guards, `boundariesSection`
- [x] New agent note "Triggers, approvals, credentials and run limits are here once you save the draft." in More settings — `cfgBodyHtml`
- [x] All four sections start collapsed on open (`spending`, `instructions`, `voice`, `actionpolicy`, `boundaries` = true) — `agents.html` `collapsed` init (~1718)
- [x] Each section is a `BuilderShell.section` with number, title, note, sub, collapsed summary and body; summary text updates in place without re-rendering the header — `refresh()` in each module (`.ag-sec-sum`)
- [x] Modules are opened when an agent opens in the builder and closed (pending fetches dropped via `gen`) on leave/switch — `AgentSpending.open/close`, `AgentVoice.open/close`, `AgentActionPolicy.open/close` (`agents.html` ~821, ~1696, ~1765, ~1814)
- [x] Stale async results for a previously opened agent never paint (generation counter) (decided: queries keyed by agent id) — `gen` in all three modules

### Boundaries

#### Header

- [x] Title "Boundaries", note "limits it runs within" — `boundariesSection`, `AgentBoundaries.note`
- [x] Sub "Your admin sets one daily AI spend limit per person; the model and the monthly token cap are this agent’s own settings." — `AgentBoundaries.sub`
- [x] Collapsed summary with daily cap: "Daily limit reached" / "$X.XX a day" (spend unknown) / "$S.SS of $C.CC today" — `AgentBoundaries.summary`
- [x] Collapsed summary without daily cap: "N tokens a month" (en-US grouping) when monthly cap set, else "No daily or monthly cap" (limits known) or "No monthly cap" (no chat config) — `AgentBoundaries.summary`

#### Readout rows

- [x] Row "Model": agent's model or "Workspace default" — `AgentBoundaries.body`
- [x] Row "Monthly tokens": formatted `token_budget_monthly` or "No cap" — `AgentBoundaries.body`
- [x] Row "Your daily AI spend" (omitted when `ag-limits-data` is null): "No daily limit" / "Used up — resets at midnight UTC" / "$C.CC a day" / "$S.SS of $C.CC used today" — `dailyValue`
- [x] Row "Data access": "Your access, narrowed to what you attach above" — `AgentBoundaries.body`
- [x] Row "Sensitive actions": "Require confirmation" — `AgentBoundaries.body`
- [x] Note (when cap > 0): "Everyone who chats here — with this agent, its preview, or anything else — has their own daily AI spend limit of $C.CC, set by your admin. It resets at midnight UTC." plus " The amount used is as of when you opened this page." when a figure is shown and not reached — `AgentBoundaries.body`
- [x] Note: "This agent reaches only what you attached under Data & resources, within **your** permissions, and it loses that the moment you do. When a teammate runs it, a Slack mention included, it also stays within their own access." — `AgentBoundaries.body`
- [x] Warning note when `policied_tables` or `sharepoint_collections_in_scope` non-empty: "A schedule, “run now” or an inbound trigger runs this agent with **your** access. For this data that means:" + list — `scopeWarning`
- [x] Policied table item "<name> (table) — only the N row(s) you can see" or "— filtered by an access policy" — `scopeWarning`
- [x] SharePoint item "<name> (SharePoint collection) — all documents in the collection" / "— only the documents you can open in SharePoint" — `scopeWarning`

#### Daily-limit freshness

- [x] A figure whose `as_of` is from an earlier UTC day is dropped (treated as unknown, not reached) — `today()`
- [x] `spent_today_usd: null` means "could not read it", never "nothing spent"; `daily_cap_usd: 0` means no daily limit — `today`, `dailyCap`
- [x] `agnes:daily-limit-reached` window event (from the preview's `daily_budget` frame) flips `limit_reached` and redraws Boundaries in place — `agents.html` listener (~2779), `redrawBoundaries`
- [x] Redraw just after each UTC midnight and when the tab becomes visible again (only if a cap > 0) — `scheduleMidnightRedraw`, `visibilitychange` listener
- [x] In-place redraw replaces only `.ag-sec-sum` text and `.ag-sec-body` HTML, keeping focus on the header toggle and any field being edited (decided: React updates only the changed text) — `redrawBoundaries`

### Spending

#### Visibility and header

- [x] Section shown only when `ag-wallet-data` is present (wallet switch on) — `AgentSpending.enabled`, `readConfig`
- [x] Title "Spending", note "what it may buy" — `sectionHtml`
- [x] Owner sub "A USD budget for paid services, paid from your own spending allowance." — `sectionHtml`
- [x] Recipient sub "What pays for your runs of this agent: your own USD budget, or the owner's if they shared it." — `sectionHtml`
- [x] Summary: "Save the agent first" / "…" (loading) / "Paid from <payer>" / "No budget" / "$N" or "$N / month" — `summary`
- [x] Body without an open agent: "Save the agent first, then give it a spending budget." — `bodyHtml`
- [x] Loading body "Loading budget…" until mandate (and recipient funding) arrive — `bodyHtml`

#### Intro and allowance

- [x] Owner intro "This is USD spending on paid services, separate from the model token budget. This agent's agent tokens (PATs) can spend this budget. It is a standing budget: one-off, or resetting every month, until it expires or you revoke it." — `introHtml`
- [x] Recipient intro "…separate from the model token budget. This is your own budget for your runs of this agent. It is a standing budget: one-off, or resetting every month, until it expires or you revoke it." — `introHtml`
- [x] No Postgres: warn "Agent spending needs the Postgres app-state backend, which this instance does not run." — `allowanceHtml` (`available: false`)
- [x] No allowance: warn "You have no spending allowance yet. Ask your wallet admin to set one before you give an agent a budget." — `allowanceHtml`
- [x] Allowance line "You pay from your own spending allowance: $L of $D left today, $L of $M left this month." (+ " Your allowance is frozen." and warn style when frozen) — `allowanceHtml`

#### Set a budget (no active mandate)

- [x] Field "Budget — USD" (decimal, placeholder "e.g. 5.00") — `formHtml` `data-sp-field="amount"`
- [x] Field "Period" select: "One-off" (`none`, default) / "Monthly, resets each month" — `formHtml`
- [x] Field "Expires" date, defaulting to today + 30 days (UTC) — `formHtml`, `blankForm`
- [x] Field "Per-purchase cap — optional, USD" (placeholder "No cap") — `formHtml`
- [x] Field "What it is for" (max 2000, placeholder "e.g. Buy hourly weather data for Prague from weather.example to feed the flood-risk dashboard") — `formHtml`, `TASK_EXAMPLE`
- [x] Hint "Name what is bought and from whom or why. The agent can only spend on what this describes." — `formHtml`
- [x] Primary button "Set budget" → "Saving…" while busy (disabled) — `formHtml`, `save`
- [x] Client validation: bad/≤0 amount or bad cap → "Enter a valid USD amount; the per-purchase cap cannot exceed the budget."; empty task → "Describe what the budget is for."; no expiry → "Pick an expiry date in the future." — `save`
- [x] Amounts accept digits with up to 6 decimals only — `parseUsd`
- [x] Expiry sent as `<date>T23:59:59Z`; budget saves immediately (not via header Save) — `save`
- [x] Recipient's new budget switches funding to own and clears "use own" mode — `save`

#### Active budget

- [x] Row "$N per month" / "$N one-off", task line, "Expires YYYY-MM-DD" (+ " · at most $C per purchase") — `mandateHtml`
- [x] Buttons "Edit" and "Revoke" (disabled while busy) — `mandateHtml`
- [x] Hint "Edit the budget, cap, expiry or task, or revoke it to stop all spending." — `mandateHtml`
- [x] Payment window hint "Payment window for newly signed payments: up to <N h|N min|N s>. A merchant can collect a signed payment until its window ends. Until it is collected, or confirmed unused after the window, the amount counts as outstanding. Revoking stops new payments and re-sends, not a payment the merchant already holds." — `windowHtml`, `duration`
- [x] Misconfigured window hint "Payment window: misconfigured on this instance, so no new payment is signed. Ask an admin." — `windowHtml`
- [x] Revoke has no confirm dialog; removes mandate immediately (recipient: re-loads funding) — `revoke`

#### Edit budget

- [x] Edit form fields "Budget — USD", "Expires", "Per-purchase cap — optional, USD", "What it is for" prefilled from the mandate (period not editable) — `editHtml`, `editForm`
- [x] Hint "Name what is bought and from whom or why. Purchases already being paid are not affected; a purchase the agent started before you update is refused and the agent retries it. Updating applies right away." — `editHtml`
- [x] Buttons "Update budget" → "Updating…" and "Cancel" — `editHtml`
- [x] Only changed fields are sent with `expected_revision`; nothing changed → "Nothing differs from the current budget." — `saveEdit`
- [x] Revision conflict: exit edit, reload/replace mandate and show "This budget changed while you were editing; review and save again." (decided: always reloads the budget, then shows the message) — `recoverConflict`

#### Sharing the budget (owner)

- [x] Heading "Others who may spend from this budget" with hint "Everything they buy counts against your allowance and this budget. A group includes people who join it later. Their own budget for this agent is used first." — `ownerShareHtml`
- [x] Spender rows ("Group <name>" or "<name> (<email>)") with "Remove" — `ownerShareHtml`, `spenderLabel`
- [x] Empty list "Only you can spend from this budget." — `ownerShareHtml`
- [x] "Add a person — by email" input (placeholder "name@example.com") + "Add person" — `ownerShareHtml`, `addSpender('user')`
- [x] "Add a group" select ("Choose a group", Everyone group excluded) + "Add group" — `ownerShareHtml`, `loadGroups`
- [x] Adding an already-listed spender just clears the input; empty input does nothing — `addSpender`
- [x] Hidden while editing the budget — `ownerShareHtml` (`S.edit`)

#### Recipient funding

- [x] Shared funding: "Paid from <payer>'s budget. Your runs of this agent are paid from <payer>'s budget. You see your own purchases, not its balance." (payer fallback "the agent owner") — `sharedHtml`, `payerName`
- [x] Switched-payer warning shows server `notice` when `switched_from` set — `sharedHtml`
- [x] "Your purchases from this budget" list: "<merchant> · $amount · <state> · <date>", "Loading your purchases…", "Nothing bought yet.", "Some of your purchases could not be loaded. Reload to try again." (up to 10, paged up to 10 pages) — `purchasesHtml`, `loadPurchases`
- [x] Button "Use my own budget instead" → shows own-budget form — `data-sp-use-own`
- [x] Back button "Keep using <payer>'s budget" in own mode — `backToSharedHtml`
- [x] No funding: "No budget pays for your runs of this agent yet. Set your own below, or ask the agent's owner to share theirs. Without one, a purchase is refused with `no_active_mandate`." — `noBudgetHtml`

#### Agent token for desktop use (owner)

- [x] Heading "Create agent token for desktop use", hint "A desktop coding agent such as Claude Code uses it with `agnes wallet` to spend this agent's budget." — `tokenHtml`
- [x] Agent not fully scoped (any of plugins/connections/tables/memory mode ≠ selected): warn "This agent can reach everything you can, so it cannot get an agent token. Only an agent with its own scope can." — `tokenHtml`, `scoped`
- [x] Fields "Token name" (default "desktop") and "Expires after" (30 days / 90 days (default) / 1 year) + "Create token" → "Creating…" — `tokenFormHtml`
- [x] Validation "Give the token a name." / "Choose an expiry between 1 day and 10 years." — `createToken`
- [x] Issued: warn "Copy the token now. It is shown once and cannot be retrieved again.", token in `<pre>`, "Copy token" → "Copied", "Done" (resets form) (decided: the token is a `CopyValue` field; the commands are a `CodeBlock`) — `issuedHtml`
- [x] Issued: "On the desktop, in a terminal, run:" with `export AGNES_CONFIG_DIR=~/.config/agnes-<slug>` / `agnes auth import-token --server <origin> --skip-verify` / `agnes wallet status` — `issuedHtml`
- [x] Issued footer "It expires on YYYY-MM-DD. The token acts as this agent, never as you, and spends the budget above." — `issuedHtml`
- [x] Copy failure "Copy failed. Select the token and copy it by hand." (decided: `CopyValue` handles copying and its failure) — `copyToken`

#### Errors

- [x] Inline error line under the section (`data-sp-err`) and under token block — `bodyHtml`, `tokenHtml`
- [x] 501 / `requires_postgres_backend` → "Agent spending needs the Postgres app-state backend, which this instance does not run." — `errMsg`
- [x] Server codes mapped to copy: standing_mandate_exists "This agent already has a standing budget. Revoke it first to set a new one.", allowance_missing, allowance_frozen "Your spending allowance is frozen.", wallet_frozen "The company wallet is frozen.", wallet_not_provisioned "The company wallet is not set up yet.", wallet_disabled "Agent spending is switched off on this instance.", invalid_period "Choose one-off or monthly.", task_is_placeholder "That is interface text, not a task. …", task_too_long "The task is too long. Keep it under 2000 characters.", purchase_in_flight "A purchase is in progress; try again in a moment." — `MESSAGES`
- [x] Spender codes: spenders_owner_only, too_many_spenders "A budget can be shared with at most 50 people and groups.", spender_cannot_run_agent, spender_not_found "No account matches that email.", spender_group_not_found "That group no longer exists." — `MESSAGES`
- [x] Other codes: amount_below_usage, agent_not_runnable, chat_access_denied, mandate_not_found "That budget no longer exists.", mandate_not_active, not_mandate_owner, agent_not_owned, agent_not_found "This agent no longer exists." — `MESSAGES`
- [x] Fallback: server message, else "Something went wrong. Try again." — `errMsg`

### Instructions from artifact

#### Visibility and header

- [x] Owner only, existing agent, voice `available` config true; hidden when the GET returns 404/501 — `AgentVoice.sectionsHtml`, `visible`, `loadInstructions`
- [x] Title "Instructions from artifact", note "where its instructions come from", sub "Let an artifact's current version be this agent's instructions, in chat and in calls." — `DEFS.instructions`
- [x] Summary "…" / "Stored prompt" / "From an artifact" / "Unavailable" (bound with warning) — `instructionsSummary`

#### Body

- [x] Note "Anyone who can edit the artifact changes how this agent behaves. Its current version is read at the start of every chat and call; the prompt in Identity is not used while an artifact is set." — `instructionsBody`
- [x] "Loading…" while fetching — `instructionsBody`
- [x] Git-bound prompt: note "This agent's prompt is bound to a template-repo file; an admin must unbind it first." — `instructionsBody`
- [x] Bound: artifact title (or "An artifact you cannot open"), "Who can change how this agent behaves: <names> (group)", buttons "Change" and "Stop using it", server warning note — `boundHtml`, `editorsHtml`
- [x] Unbound/Change: "Find an artifact" search (placeholder "Search by title"), debounced 250 ms, opens with an initial search (decided: the shared `DebouncedSearchInput`, 300 ms) — `pickerHtml`, `onField`, `openPicker`, `SEARCH_DELAY_MS`
- [x] Results: "Searching…", "No artifact matches.", rows with title ("Untitled") + owner and "Use" button; trashed excluded — `resultsHtml`, `search`
- [x] "Cancel" in picker only when an artifact is already bound — `pickerHtml`
- [x] "Use" binds immediately (PUT), "Stop using it" unbinds immediately (DELETE) — not part of header Save — `bind`, `unbind`
- [x] Search 403/404 → "Artifacts are switched off on this instance." — `search`
- [x] Error copy: artifact_not_found, instructions_too_long "The artifact is too long to be an agent's instructions. Shorten it first.", instruction_artifact_owner_cannot_read "The agent's owner cannot read the artifact. Share it with them first.", instruction_artifact_unreadable, requires_postgres_backend "This needs the Postgres app-state backend, which this instance does not run.", fallback "Something went wrong. Try again." — `MESSAGES`, `errMsg`

### Voice calls

#### Visibility and header

- [x] Owner only, existing agent, voice `available`; hidden on 404 from voice-settings — `visible`, `loadVoice`
- [x] Title "Voice calls", note "how people call it", sub "Let people call this agent from its card or by phone, and see how much it is called." — `DEFS.voice`
- [x] Summary "…" / "Unavailable" / "Off" / "On" / "On · <number>" — `voiceSummary`
- [x] Not-ready warning "Calls are switched on, but an admin still has to finish setting them up. Until then nobody sees the Call button." when config `ready` false — `voiceBody`
- [x] "Loading…" while fetching; load error shown inline — `voiceBody`

#### Fields

- [x] Checkbox "People can call this agent" — `data-vv-field="enabled"`
- [x] "Voice — optional" text (placeholder "Instance default", max 64) — `data-vv-field="voice_name"`
- [x] "Language" select: "Detect from the caller" / "Czech" / "English" — `LANGUAGES`
- [x] "Phone number — optional" (tel, placeholder "+420…", max 16) + hint "The number callers dial to reach this agent. Only people who registered their own number in their profile get through." — `voiceBody`
- [x] Checkbox "Ask phone callers for their personal PIN" + hint "Callers set their PIN on their profile page. Browser calls do not ask for it." — `voiceBody`
- [x] Phone number normalized (spaces, parentheses, dashes stripped; empty → null) — `voiceBodyOf`

#### Extension and dial string

- [x] "Agent extension: <ext>"; without dial string hint "Callers type this code after dialling the switchboard, once an admin sets one up." — `phoneLineHtml`
- [x] Read-only "Dial string" field + hint "Callers dial the switchboard <number> and type <ext>. Saved in a contact, the dial string waits a few seconds and types the extension by itself." (decided: `CopyValue` field) — `phoneLineHtml`
- [x] "Copy dial string" → message "Copied." (decided: the dial string is a `CopyValue` field, which copies and says Copied) — `copyDial`
- [x] "Add to contacts" downloads `<slug>.vcf` vCard (FN/N agent name, TEL dial string, NOTE "Agent extension <ext> on <switchboard>") — `downloadVcard`

#### Usage

- [x] "This month: N call(s), M of L minutes." (+ " On a call now: K.") — `usageHtml`
- [x] "Up to N calls at once, each up to M minutes." — `usageHtml`

#### Save / dirty

- [x] Changes are staged, not saved: footer "Not saved yet. Use Save at the top." + "Revert" appear only when form differs from saved — `voicePending`, `data-vv-foot`
- [x] Contributes pending item {key 'voice', title 'Calls'} to the header's unsaved state — `AgentVoice.pending`, `sectionWork`
- [x] Header Save commits voice via PUT; on success updates `agent.voice_enabled` — `commit`, `saveVoice`
- [x] Editing a field hides the "Copied." message (decided: no separate Copied line; `CopyValue` announces it) — `onField`
- [x] Error copy: twilio_number_taken "Another agent already answers this phone number.", agent_extensions_exhausted "Every agent extension on this instance is in use, so calls cannot be turned on for another agent.", 422 fallback "Check the voice name and the phone number. Write the number in international format, for example +420 followed by the number." — `MESSAGES`, `errMsg(e, 'invalid_voice_settings')`

#### In-progress call presence

- [x] On page load an in-progress phone call is restored as a presence pill (browser calls ignored; terminal state shows end text) (decided: the builder reuses chat's `useVoiceCall` + `VoiceCallBar` at the top of the configuration pane) — `AgnesVoiceCall.restore` (`agents.html` ~7182), `voice_call.js` `showPresence`, `applyPendingEnd`
- [x] Leaving the page hangs up an active browser call (decided: `useVoiceCall` sends the hang-up on `pagehide` and on unmount) — `voice_call.js` `onPageHide`
- [x] Call button (`data-ag-call`) appears only on list cards, not in the builder (out of scope; Call availability = `ready` + `voice_enabled` + can_chat) — `callButtonHtml`

### Action policy

#### Visibility and header

- [x] Owner only, existing agent — `AgentActionPolicy.sectionsHtml`
- [x] Title "Action policy", note "what it may do as a report action", sub "Choose the tools this agent may call when a reader runs it from a report, and limit the values it may use." — `sectionsHtml`
- [x] Summary "…" / "Unavailable" / "Off" / "N tool(s)" — `summary`

#### Body

- [x] Intro "In a report, this agent can run as an action: a reader prepares it, checks the exact task, and approves it, and the agent then makes one write using only the tools you allow here, with the reader's own sign-in. Without an allowed tool the agent cannot be used as an action." — `body`
- [x] Switch-off warning "Report actions are switched off on this instance, so a saved policy has no effect yet. Ask an admin to turn on the Report actions switch." — `body`, `ag-action-config.report_actions`
- [x] "Loading…" / load error inline — `body`
- [x] "Filter tools" text filter shown when more than 6 tools; matches name, description, source (decided: design `SearchInput`) — `FILTER_FROM`, `toolsHtml`, `onInput`
- [x] Tools grouped under source-name headings — `toolsHtml`
- [x] Empty states "No tool matches the filter." / "This agent reaches no connected tools. Connect an MCP server and give the agent access to it first." — `toolsHtml`

#### Tool rows

- [x] Checkbox per tool with bold name, "changes data" hint for mutating tools, description — `toolHtml`
- [x] Tool unusable in action mode: checkbox disabled when off, warn "Not usable in an action: this connection uses one shared login, and an action always signs in as the reader." (+ " Untick it to save." when on) — `toolHtml`
- [x] Tool with no argument schema: "This tool publishes no argument list, so its values cannot be limited here." (+ " Existing limits stay as saved.") — `toolHtml`
- [x] Orphan (saved but unreachable) tool row: "Saved, but the agent cannot reach this tool right now. Its limits are kept as they are; untick to remove it." — `orphanHtml`

#### Argument limits

- [x] Argument label: bold name + kind hint ("one of a fixed list" / type / "any") + description — `argHtml`
- [x] Non-scalar argument: "Not constrainable here: only text, number, yes/no and fixed-list arguments can be limited." — `argHtml`
- [x] Mode select "Anything the agent decides" / "Always this value" / "One of these values" — `argHtml`
- [x] Fixed value input: select for enum (JSON-quoted strings) and boolean, number input (step 1 for integer), text (max 512) — `valueInputHtml`
- [x] Allowed values: checkboxes for enum/boolean, textarea "One value per line" for others — `allowedInputHtml`
- [x] Switching to fixed on enum/boolean preselects first option / "true" — `onChange`
- [x] Saved limit the form cannot represent: warn "Kept as saved: <json>. This form cannot edit it." + "Remove this restriction" — `lockedHtml`
- [x] Saved limits for args not in schema: warn "Saved limits this form cannot show, kept as they are: …" + "Remove <arg>" buttons — `toolHtml`
- [x] Validation on save: "<tool> / <arg>: enter the value", "<tool> / <arg>: give at least one allowed value", "<arg>: enter a whole number" / "enter a number", "<arg>: choose one of the listed values" — `compose`, `typed`

#### Save / dirty

- [x] Staged: footer "Not saved yet. Use Save at the top." + "Revert" when view differs from baseline — `pending`, `body`
- [x] Contributes pending item {key 'actionpolicy', title 'Action policy'} to header unsaved state — `AgentActionPolicy.pending`, `sectionWork`
- [x] Header Save commits via PUT agent `{action_policy}` after any in-flight tool reload; server `action_policy_warnings` shown as warn note — `commit`, `save`
- [x] After an agent save, tool list reloads keeping unsaved drafts and toggles — `reloadTools` (`agents.html` ~707), `carryDrafts`
- [x] Any edit clears the section's message/error — `clearMessages`
- [x] Controls disabled while busy — `dis()`
- [x] Error copy: 501 → "Action policies need the Postgres app-state backend, which this instance does not run.", unknown_action_tool "One of the tools is no longer available. Reload the page and pick again.", fallback "Something went wrong. Try again." — `MESSAGES`, `errMsg`

### Save integration (these sections)

#### Header Save and toasts

- [x] Header Save saves the agent first, then commits AgentAutonomy, AgentActionPolicy, AgentVoice in turn — `saveAll`
- [x] Partial failure: failed sections are expanded, More settings opened, first failed section scrolled into view — `saveAll`
- [x] Toast (error) "Saved everything except <names>. The section shows why." or "<names> wasn’t saved. The section shows why." — `saveAll`
- [x] Success toast "Saved." or "Saved. Everyone it's shared with sees the change right away." — `savedToast`
- [x] Unexpected failure toast "Could not save. Try again." — `saveAll`
- [x] Pending voice/action-policy work counts as unsaved for the leave guard and Save button — `hasUnsaved`, `sectionWork`

## API calls

- `GET /agents/build` — page (server)
- `PUT /api/v1/agents/{id}` — save agent fields
- `POST /api/v1/agents` — create agent on first save
- `GET /api/v1/agents` — refresh sharing state after Share dialog
- `GET /api/v1/agents/index` — run status for header pill
- `GET /api/v1/agents/{id}/credentials` — agent's own tokens
- `PUT /api/v1/agents/{id}/credentials/mcp_source/{source}` — save agent token
- `DELETE /api/v1/agents/{id}/credentials/mcp_source/{source}` — remove agent token
- `GET /api/v1/agents/{id}/tools` — "Tools for you" toolset check
- `GET /api/mcp/passthrough/tools` — connection pool
- `GET /api/v1/wallet/access?limit=200&offset=…` — purchased accesses as connections
- `GET /api/marketplace/items?tab=curated&page_size=100` and `?tab=flea&page_size=100` — capabilities pool
- `GET /api/me/connections` — sign-in state of attached connections missing from the pool
- `GET /api/mcp/sources/{id}/oauth/authorize` — link target for Sign in / Reconnect (OAuth)
- `GET /api/v1/agents/{slug}/schedules` — list schedules (with `runs_available`)
- `GET /api/v2/marketplace/skills` — skills for the schedule Skill picker
- `POST /api/agents/{id}/builder/engine-reply` — sanitize a reply's text or a proposed patch into the builder envelope
- `GET /api/chat/sessions?profile=agent-builder&subject={agentId}` — find the agent's builder conversation
- `GET /api/chat/sessions/{sid}/messages?limit=200&cursor=…` — page through the builder conversation to restore it
- `GET /api/v1/agents/{id}` — load the agent before a recipient's preview
- `POST /api/v1/agents/{id}/template` — save the agent as a private template
- `GET /api/v1/agents/{id}/reach` — what the agent can reach, for the About view
- `/api/v1/agents/{id}/{suffix}` — standing instructions fetch helper (`standingFetch`, continues past this range)
- Preview and builder sessions via `BuilderPreview` (`POST /api/chat/sessions` + WebSocket)
- GET `/api/v1/agents/{id}/standing-instructions` — load standing instructions
- POST `/api/v1/agents/{id}/standing-instructions` — add one
- PATCH `/api/v1/agents/{id}/standing-instructions/{iid}` — edit (with `expected_revision_id`)
- DELETE `/api/v1/agents/{id}/standing-instructions/{iid}` — remove
- POST `/api/v1/agents/{id}/standing-instruction-revisions/{rev}/undo` — undo remove
- PUT / DELETE `/api/v1/agents/{id}/standing-instructions/{iid}/sharing` — share / unshare
- POST `/api/agents/{id}/builder/turn` — one-shot builder turn (`apply:false`)
- POST `/api/chat/uploads` — image upload for the engine builder session
- (WebSocket) builder engine session / preview session — `builderEngine.send|cancel|answerQuestion|decideApproval`, `preview.*`
- GET `/api/v1/agents/{slug}/schedules` — list (via `loadSchedules`)
- POST `/api/v1/agents/{slug}/schedules` — create (incl. template suggestion)
- PATCH `/api/v1/agents/{slug}/schedules/{id}` — toggle / edit
- DELETE `/api/v1/agents/{slug}/schedules/{id}` — delete
- POST `/api/v1/agents/{slug}/schedules/{id}/runs` — run now
- GET `/api/v1/agents/{slug}/runs/{run_id}` — poll run status
- GET `/api/v1/agents` — boot load
- GET `/api/mcp/passthrough/tools` — MCP tools → source map for approvals groups
- GET `/api/v1/agents/{slug}/triggers` — list triggers
- POST `/api/v1/agents/{slug}/triggers` — create trigger (returns secret once)
- PATCH `/api/v1/agents/{slug}/triggers/{id}` — enable/disable
- DELETE `/api/v1/agents/{slug}/triggers/{id}` — delete trigger
- POST `/api/v1/agents/{slug}/triggers/{id}/rotate-secret` — rotate signing secret
- GET `/api/v1/agents/{slug}/triggers/{id}/deliveries?limit=20` — recent deliveries
- GET `/api/v1/agents/{id}/tool-approvals` — approvals + available tools
- PUT `/api/v1/agents/{id}/tool-approvals` — save approvals
- GET `/api/v1/agents/{id}/credentials` — list credentials
- PUT `/api/v1/agents/{id}/credentials/{kind}/{ref}` — store/replace credential (`value`, `config.allowed_repos`)
- DELETE `/api/v1/agents/{id}/credentials/{kind}/{ref}` — remove credential
- GET `/api/v1/agents/{id}/execution-profile` — profile, policy, effective
- PUT `/api/v1/agents/{id}/execution-profile` — save profile (empty body resets)
- PUT `/api/v1/agents/{id}` — change `runtime`
- GET `/api/v1/agents/{slug}/runs?limit=20[&cursor=]` — run history
- GET `/api/v1/agents/{slug}/runs/{id}` — run detail
- POST `/api/v1/agents/{slug}/runs/{id}/acknowledge` — dismiss attention
- POST `/api/v1/agent-runs/{id}/cancel` — request stop
- GET `/api/v1/agents/{id}/allow-in-channels` — channel allowance + channels
- PUT `/api/v1/agents/{id}/allow-in-channels` — set `allowed`
- GET `/api/v1/agents/{id}/instruction-revisions?limit=6` — revision list
- GET `/api/v1/agents/{id}/instruction-revisions/{rev}` — revision text
- POST `/api/v1/agents/{id}/instruction-revisions/{rev}/restore` — restore revision
- `GET /api/v1/wallet/mandates?status=active&limit=500&agent_id=<id>` — active standing budget for the agent
- `POST /api/v1/wallet/mandates` — set a budget
- `PATCH /api/v1/wallet/mandates/<id>` — edit budget fields or spenders (`expected_revision`)
- `DELETE /api/v1/wallet/mandates/<id>` — revoke budget
- `GET /api/v1/wallet/funding?agent_id=<id>` — recipient: what pays for their runs
- `GET /api/v1/wallet/my/purchases?limit=50&agent=<id>&cursor=` — recipient's purchases from the shared budget
- `GET /api/sharing/groups` — groups for the spender picker
- `POST /api/v1/agents/<id>/tokens` — create agent token (PAT) for desktop use
- `GET|PUT|DELETE /api/v1/agents/<id>/instruction-artifact` — read / bind / unbind instructions artifact
- `GET /api/artifacts?view=all&include_trashed=false&limit=20&q=` — artifact picker search
- `GET|PUT /api/v1/agents/<id>/voice-settings` — voice settings, usage, extension, dial string
- `GET /api/v1/agents/<id>` — current `action_policy`
- `GET /api/v1/agents/<id>/action-tools` — tools available for action policy
- `PUT /api/v1/agents/<id>` `{action_policy}` — save action policy
- `GET /api/v1/voice/calls/current` — restore in-progress call presence
- POST `/api/chat/sessions` — open a preview session (`agent_slug`) or the builder conversation (`profile: agent-builder`, `profile_context`)
- POST `/api/chat/sessions/{id}/ticket` — re-ticket a session whose socket dropped
- DELETE `/api/chat/sessions/{id}` — archive a preview session on Restart, page leave, or a late-created session
- WS `{session.ws_url}` — frames out `user_msg` (+`client_msg_id`), `question_answer`, `approval_decision`, `cancel`; in `ready`, `runner_ready`, `token`, `tool_call`, `tool_result`, `activity`, `assistant_message`, `done`, `question_request/resolved/answer_refused`, `approval_request/resolved`, `error`, `user_message_nack`, `user_message_ack`
- POST `{builder turn url}` — one-shot builder turn via `BuilderShell.turn` (fallback transport)
- GET `/api/v1/agents/{id}` — re-read a non-editable agent before previewing
- GET `/api/v1/agents/index` — run status for the header pill
- GET `/api/v1/agents` — refresh sharing after the Share dialog saves
- POST `/api/v1/agents/{id}/template` — Save as template (`access: private`)
- GET `/api/sharing/groups`, GET `/api/sharing/{type}/{id}`, PUT `/api/sharing/{type}/{id}`, POST `/api/sharing/{type}/{id}/declines/seen` — share dialog
- GET `/api/v1/agent-runs/attention?limit=1` — attention count (run_status.js)

## Feature switches and server config read

- `agent_profiles.enabled` / `AGNES_AGENT_PROFILES_ENABLED` (`get_agent_profiles_enabled`) — page on/off, feature-off page guard `agent_profiles`
- new look (`look_next`) — feature-off page vs redirect
- chat availability (`chat_is_available`) and CHAT resource grant (`can_access`) — chat notices, `can_chat`
- `get_agent_inbound_triggers_enabled` — autonomy config
- `tools_runtime_available` — autonomy config
- `chat.daily_anthropic_spend_usd` (running chat config) — daily limit island
- switch `wallet` — wallet island
- voice config `enabled` + `require_voice_ready` — voice island
- switch `report_actions` — action config
- standing instructions `settings.enabled()` — standing marker
- switch `agent_artifact_reach` — artifact reach note
- switch `agent_instruction_history` — instruction history marker
- `can_agent_panel` (`_agent_panel_nav_enabled`) — agent panel island
- `agent_attention_count` — attention notice and tab count
- `#ag-limits-data` (`LIMITS`: `daily_cap_usd`, `spent_today_usd`, `limit_reached`, `as_of`) — Boundaries readout
- `VIEWER.is_admin` (`IS_ADMIN`) — More settings open by default
- `VIEWER.chat_enabled` (`CHAT_ENABLED`), `VIEWER.can_chat` (`CAN_CHAT`) — About callouts and Preview/Chat buttons
- `#ag-standing-config` present (`STANDING_ON`) — Standing instructions section
- `AgentSpending.enabled()` — spending section
- `[data-agnes-island="agent-panel"]` present (`AGENT_PANEL_ON`) — "Agent panel" menu item
- Schedules 403 `agent_profiles_disabled` — agents turned off on the instance
- `runs_available` from schedules list — Run now availability (DuckDB backend has none)
- Builder `engine` name from engine-reply — scripted stand-in notice
- `llmUnavailable` latched from a turn — no model configured
- `#ag-standing-config` (`standing_instructions_enabled`) — `STANDING_ON`
- `#ag-viewer` JSON: `is_admin`, `builder_only` — `IS_ADMIN`, `BUILDER_ONLY`
- `#ag-template-prefill` JSON (`template_prefill`) — `templatePrefill`
- `engineTransport` (engine vs one-shot builder) and `llmUnavailable` (no model) runtime states
- sessionStorage `agnes.agentBuilder.brief` — `takeBuilderBrief`
- Constants: message limit `BuilderShell.MAX_MSG_CHARS` (4,000), file 512 KB, image 640 KB, attach 20,000 chars
- `prefers-reduced-motion` — `focusInstructions`, `focusScheduleForm`
- Tour once-only gate in localStorage — `tour.js` `autoLaunchTour`
- `#ag-autonomy-config.inbound_triggers_enabled` — `get_agent_inbound_triggers_enabled()` (instance.yaml `agents.inbound_triggers.enabled`); false shows the fire-URL-404 warning
- `#ag-autonomy-config.tools_runtime` — `tools_runtime_available()` (PG + LLM runtime + foundation MCP); gates Runtime select and Execution copy
- `#ag-instruction-history-config` — switch `agent_instruction_history` (`_instruction_history_enabled`); gates Instruction history section
- `IS_ADMIN` (host) — "More settings" open by default for admins on existing agents
- `window.runStatus` (mark/outcome/label/refreshAttentionCount), `window.AgnesTime`, `window.appToast`, `window.confirmModal`, `window.BuilderShell` — shared host helpers used by these modules
- `wallet` switch → `ag-wallet-data` (`_wallet_spending`: `available`, `allowance{daily_usd, monthly_usd, frozen, spent_today_usd, spent_month_usd}`) gates Spending
- `chat.daily_anthropic_spend_usd` running chat config → `ag-limits-data` (`_daily_spend_limit`: `daily_cap_usd, spent_today_usd, limit_reached, as_of`) for Boundaries
- `report_actions` switch → `ag-action-config.report_actions` (warning only; section shows regardless)
- Voice config `voice_config().enabled` / `require_voice_ready()` → `ag-voice-config` (`available`, `ready`, `worklet_url`) gates Instructions-from-artifact and Voice calls
- Agent fields read: `mine`, `model`, `token_budget_monthly`, `policied_tables`, `sharepoint_collections_in_scope`, `plugins_mode`/`connections_mode`/`tables_mode`/`memory_mode`, `voice_enabled`, `slug`, `card.ownership.kind`
- Postgres app-state backend required (501 / `requires_postgres_backend`) for spending, voice, instructions artifact and action policy
- `#ag-viewer` JSON: `is_admin` (share dialog scope), `chat_enabled`, `can_chat`, `builder_only`
- `AGENT_PANEL_ON` / `can_agent_panel` — "Agent panel" menu item and the agent-panel island
- `llmUnavailable` (latched from `builder_llm_unavailable`) — no-model notice, readonly composer
- `engineTransport` / `fallbackShown` — chat-engine vs one-shot builder transport
- `convEngine === 'stub'` (`AGNES_BUILDER_STUB` or no credential) — scripted stand-in notice
- `ag-limits-data` `LIMITS.daily_cap_usd` — redraw on `agnes:daily-limit-reached`
- `data-look="next"`, `data-palette="next"`, `data-theme="dark"` — floating surfaces and status-label ink
