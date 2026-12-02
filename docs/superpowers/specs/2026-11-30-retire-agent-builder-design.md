# Retire the agent builder: agents are made in chat, set up in the panel

Date: 2026-11-30 · Status: proposal, approach and template rule decided, awaiting approval

## Intent

People find the agent builder (`/agents/build`) confusing: a page with its own
chat with a "builder", about twenty settings sections, a Preview conversation,
drafts and **Mark ready**. Making an agent should be as simple as telling
your Agnes what you want. Changing an agent afterwards must stay possible
and visible: every setting the builder offers today keeps a home where its
owner can see and change it.

## What exists today (verified in the code, 2026-11-30)

- **The builder** is the route `web/src/routes/agents/build.tsx` on
  `BuilderShell`. Its UI lives in `web/src/features/agent-builder/` (about
  9,400 lines), with `app/api/agent_builder.py` (the builder conversation)
  and `app/api/agent_builder_page.py` on the server, the MCP tool
  `agent_builder_propose`, and a builder chat profile in `app/chat/profiles.py`.
  `app/api/builder_core.py` and the `BuilderShell` pattern are shared with the
  skill, data-package, MCP-source, semantic-model and studio builders, so they
  stay.
- **Making an agent in chat** already works (switch `agent_chat_setup`,
  `app/user_docs/creating-agents-from-chat.md`). The agent is created at once,
  is ready, opens with its own setup questions, and has Undo for 24 hours.
- **Changing an agent in chat** already covers everything the builder can set
  (`agent_settings_update`, `app/api/agent_settings_fields.py`), with Undo and
  approval cards for changes that let the agent do more.
- **The agent panel** (switch `agent_panel`,
  `web/src/features/agent-panel-compact/`) is the right column beside an
  agent's chat. Its cards are About (What I do, instructions and Asks before,
  all editable in place), Works with (with **Add** for a connection),
  Activity, In progress, Outputs, Schedule (Run now, Pause, Delete; adding and
  editing a schedule still opens the builder), Spending, Place and
  Responsibilities.
- **New agent without the builder** exists in the simple agents list (switch
  `simple_agents_list`): **+** asks only for a name (`NewAgentDialog`) and
  opens the agent's chat.
- **Ways into the builder** (each must get a new target):
  1. **+** on Agents → template gallery, **Build it**, **Start blank**
     (`NewAgentGallery`, `AgentsWelcome`, `templateModel.ts`).
  2. **Edit agent** in the agent's **More actions** (`chat/agentPage.ts`,
     `agents-list/AgentDetail.tsx`).
  3. **Edit agent** in the panel's About card and **Settings** in the panel
     header (`AboutCard.tsx`, `agent-panel/PanelBody.tsx`,
     `builder_path` in `app/api/agent_panel.py`).
  4. Schedule **Edit**, **Add one**, **Manage schedules**
     (`CompactAgentPanel.tsx`, `AgentDetail.tsx`).
  5. "Make an agent from this answer" in chat (`chat/answerHandoff.ts`).
  6. **Duplicate** and **Save as template** follow-ups
     (`routes/agents/index.tsx`), the share dialog
     (`share-dialog/ShareDialog.tsx`), and the "Copy: …" link a chat
     duplicate reveals (`agent_settings_fields.py`).
  7. Deep links with `?open=…&section=…` from notices and docs
     (`routeGate.ts`, redirect `agents_builder`).

## How other platforms do it (research, 2026-11-30)

- **Grok Bot**: **New Bot** asks only for a name and picture; the job goes in
  the first message. Clicking the bot's name in its chat opens its details.
  Approval rules are account-wide; there is no model picker.
- **Notion custom agents**: each agent is a page with **Chat / Activity /
  Settings** tabs; Settings holds instructions, triggers, tools and model.
- **Microsoft Agent Builder**: **Describe** (chat) and **Configure** (form) stay
  in sync; you can keep refining by talking.
- **ChatGPT GPTs and Gemini Gems**, the classic builder pages, are being
  retired or folded into other products.
- Anti-pattern seen: settings reachable only through chat cannot be
  inspected (Grok Bots cannot show their own review rules). Hence the
  visible settings surface below.

## Goals

- Making an agent never shows a builder: a name (and optionally what it
  should do), then the agent's own chat.
- Everything an owner changes often is editable in the agent panel without
  leaving the chat.
- Every other setting the builder has today is on one plain **Advanced
  settings** page, reachable from the panel and from the agent's menu.
- Old links to `/agents/build` keep working.

## Non-goals

- Sharing agents: unchanged (the share dialog stays as it is).
- The CLI and MCP surfaces for agents: unchanged, except removing
  `agent_builder_propose`.
- The other builders (skills, data packages, MCP sources, semantic models,
  studio) and `BuilderShell` itself.
- The macOS app: its parity row `agents.builder` is updated in a follow-up
  through the macOS parity process.
- Changing what any setting does, who may change it, or which changes need an
  approval card.

## Anti-goals

- A setting the builder has today that no surface shows any more.
- A second, smaller builder: the Advanced settings page has no chat, no
  Preview and no drafts.
- Settings reachable only by talking to the agent.

## Approaches considered

- **A. Everything in the panel.** A gear switches the panel into a wider
  settings mode. Never leaves the chat, but the large sections (allowed
  actions, triggers, spending: 450–760 lines each today) do not fit a narrow
  column.
- **B. A Settings tab beside the agent's chat** (Notion-style) holding every
  setting as one form. Simple and roomy, but every small change takes you
  away from the conversation.
- **C. Panel for the frequent settings, Advanced settings page for the rest.**
  **Chosen** by Zdeněk on 2026-11-30: quick edits stay beside the chat, the
  heavy sections get a full page, and the page reuses today's section
  components.

## Design

### 1. Making an agent

- **+** on Agents creates the agent at once, with no dialog, and opens its
  chat. Until it knows its job it is called **New agent**.
- Its first message is today's setup opening (`src/agent_chat_setup/opening.py`):
  what should I do for you, and what should I check with you before acting
  (1–4, S to skip). An agent made with **+** always asks the job question,
  even where `agent_opens_ready` is on, because it has no job yet; the
  check-before question follows that switch as today.
- When the person answers the job question, the agent saves it as its role
  and instructions (as today) **and renames itself after the job**, shown in
  the answer as "Name: New agent → Pipeline Watch · Rename · Undo". It renames
  itself only while its name is still the placeholder: a name the person set
  is never replaced. Renaming later: Name in the panel, or asking the agent.
- Below the first message, chips **Start from a template** (the most used
  templates and **All templates…**, which opens today's gallery). Picking one
  gives this agent the template's content and proposes its suggested data,
  connections and schedule as approval cards (see Decided).
- A **+** agent that still carries the placeholder name 24 hours after it
  was created, and that nobody wrote to, is deleted by a daily job, so a stray
  click leaves nothing (the checks of today's creation undo: no message, no
  channel, no computer, no run; today's undo record covers only chat-created
  agents, so the job keys on the placeholder name). *(My call.)*
- Today a template copies its suggested data onto the agent at creation;
  under the new rule that data becomes a proposal card too.
- Asking Agnes in chat ("create an agent that …") and "Make it an agent" on an
  answer are unchanged; there the job is known, so the agent is named from it
  at creation, as `create_agent_from_conversation` already does.
- **Duplicate** opens the copy's chat; the "Copy: …" link points there too.
- The name dialog (`NewAgentDialog`), **Build it** and **Start blank** go away.

### 2. The agent panel (frequent settings)

The panel keeps its cards. Changes:

| Card | Becomes editable in place |
|---|---|
| **About** | Name (today only via **Rename** in the list), What I do, instructions, Asks before. **Edit agent** becomes **Advanced settings** |
| **Works with** | **Add** and remove for data, files and memory, plugins and skills, besides connections (today's ingredient picker, `IngredientPicker`, in the panel width) |
| **Schedule** | **Add schedule** and **Edit** open the schedule editor in the panel (cadence with `CadenceEditor`, prompt, on/off) instead of the builder |
| **Spending** | Unchanged (shows the mandate; changing it is on the Advanced page) |

The in-place editing above goes into `CompactAgentPanel` (the panel beside an
agent's chat on Agents). The older chat side pane (`agent-panel/PanelBody.tsx`)
gets no new editing: its **Settings** button becomes **Advanced settings** and
its Schedules tab links to the Schedules section of that page. *(My call: the
lasting conversation lives on Agents, so one panel carries the editing.)*

### 3. Advanced settings page

- A `FormPage` route, for example
  `/agents/settings?open=<agent id>&section=<section>` (the exact path is
  the builder's call; keeping `open` and `section` makes the old deep links a
  plain rewrite).
- Who may open it, and who sees it read-only, is exactly who may open the
  builder today: the owner, an admin for the system-owned agents
  `may_manage_agent` allows, and read-only for anyone the builder showed
  read-only. Nobody gains or loses access.
- It reuses today's section components where they fit, without the builder
  conversation, Preview or **Save draft / Mark ready**. Sections that already
  save themselves (autonomy, schedules, triggers, credentials and the like)
  keep doing so. The fields the builder saved together through
  `PUT /agents/{id}` (name, role, instructions, tone, greeting, data,
  plugins, connections, surfaces) save each change on its own as the panel
  already does (`useSettingsSave`: on blur or pick, with **Undo**). Approval
  cards for changes that let the agent do more are unchanged. *(My call:
  one save model across panel and page, no unsaved-changes state.)*
- Sections, in this order: **About** (who the agent reaches, today's builder
  About view `AboutReach`), **Identity** (tone, greeting, address read-only,
  instructions from an artifact, instruction history, and **Your standing
  instructions** where that switch is on), **Data & resources**
  and **Capabilities** (the full lists), **Schedules** (full list),
  **Approvals** (my approval level, unattended tools, shared approvals),
  **Allowed actions**, **Triggers**, **Execution** (runtime, answer review,
  run limits, internet access, computer), **Credentials**, **Team channels**,
  **Voice**, **Surfaces**, **Spending**, **Boundaries** (model, monthly token
  cap, daily limit) and **Runs**. A section the instance has switched off is
  not shown, as today.
- The page header carries the agent's lifecycle actions: **Pause / Resume**,
  **Duplicate**, **Save as template**, **Delete…**.

### 4. Drafts and the address

- New agents are created **ready**, as chat-created agents already are. The
  address (slug) follows the name until the agent names itself after its job,
  then it is fixed (today's draft slug-follow rule in
  `app/api/agents_builder_shared.py`, applied to the placeholder period instead
  of the draft period).
- Existing draft agents stay drafts. The Advanced settings page shows a note
  "This agent is a draft" with **Mark ready**; nothing else about drafts is
  shown.

### 5. Old links

`/agents/build?open=<id>[&section=…]` redirects to the Advanced settings page
with the same parameters; `?new=1` and `?template=…` redirect to Agents with
the new-agent dialog or the template open. The route record
`web/pages/agents.build.json` becomes a redirect.

### 6. Removed

- The builder route and its shell hook, the builder conversation
  (`app/api/agent_builder.py`, after its `PATCHABLE` / `_sanitize_patch`
  move to their own module, since `agent_settings_changes.py` imports them),
  the builder chat profile, the MCP tool `agent_builder_propose` and the
  Preview pane. `GET /api/v1/agent-builder/page-context` stays: the Advanced
  settings page and the panel's pickers read it.
- Section components move from `features/agent-builder/` to the Advanced
  settings feature folder; whatever only the builder used is deleted.

### 7. Rollout

- One rollout switch, for example `agent_builder_retired` (starts off, with
  its issue and date), covers sections 1–5. Off: today's behaviour. On: the
  new flow and the redirects.
- The one-click **+** needs `agent_chat_setup` as well (the setup questions
  and the self-naming run only there). Where `agent_chat_setup` is off, **+**
  keeps today's name dialog. `simple_agents_list` does not matter, and where
  `agent_panel` is off the Advanced settings page holds every setting (the
  panel only adds quicker edits). So deleting the builder leaves no instance
  without a way to create or set up an agent. *(My call.)*
- First PR: the one-click +, panel editing, Advanced settings page and
  redirects behind the switch. Turn it on at Keboola dev, then Keboola prod,
  then other instances.
- Second PR, after it has run on prod: delete the builder (section 6) and the
  switch. The split is justified because the deletion depends on the first
  PR being verified in production.

### 8. Documentation and coupled surfaces

Same PR as the change: `app/user_docs/agents.md` (**Building an agent**
rewritten as **Creating and setting up an agent**), `agent-panel.md`,
`creating-agents-from-chat.md`, the web guide skill
(`agnes-web-guide/references/user-pages.md`), `GLOSSARY.md` (agent panel
entry, builder references), `docs/agents.md`, the C4 model (builder core
description), and a changelog fragment.

## Decided

- **+ creates the agent at once and the agent names itself after its job**,
  Zdeněk, 2026-11-30. Rejected: a name dialog first, and + opening the
  person's Agnes chat to ask what agent they want.

- **Approach C** (panel + Advanced settings), Zdeněk, 2026-11-30.
- **Templates propose, they do not apply** (option A), Zdeněk, 2026-11-30.
  **Use template** creates the agent with the template's content only (role,
  instructions, tone, greeting). In its first message the agent proposes the
  template's suggested data, connections and schedule as the same approval
  cards a chat change uses (**Apply change** / **Decline**). Preset
  application for built-in templates (`apply_template_presets` in
  `app/api/agents_admin.py`, `app/agent_templates/__init__.py`) is not used on
  this path; no built-in template carries presets today. Rejected: applying
  everything at once, because the agent would gain access and a token-spending
  schedule nobody looked at.

## Left to the builder

- The exact path of the Advanced settings page.
- How the panel shows the ingredient picker and schedule editor at its width
  (inline expand or a small dialog), within the pattern catalogue.
- Which section components need small changes to work outside
  `BuilderShell`.

## Success looks like

- A new user makes an agent from Agents or from chat without seeing a builder.
- Every setting the builder had is visible and changeable either in the panel
  or on Advanced settings (checked against the section list above).
- Every old link lands on the right agent and section.

## Addendum, 1 Dec 2026: the panel is the editor

After the zs-test click-through, and a survey of 13 agent products (most keep tone inside the
instructions, keep a description for people apart from the instructions, put schedules and triggers
together, treat repository access as a connection, and hide runtime settings), Zdeněk chose:

- **About**: name, what it's for with what it answers for (the Responsibilities list moved in),
  instructions, asks before. Tone and greeting have no field; stored values keep working and the
  agent changes them when asked in its chat.
- **Works with**: data and files, skills and plugins, connections, Git access (listed, removable;
  added by asking the agent, which shows the secure token card) and, for the personal agent, the
  artifacts it watches.
- **When it runs**: schedules and triggers (listed, paused, deleted; created by asking the agent).
- **Where you reach it**: web chat, team channels, voice calls. Surfaces other than web chat were
  only plans, so they are not shown.
- The ⋯ menu has no Advanced settings or Artifact watching item. **Technical settings**, linked at
  the bottom of the panel, holds instruction sources and history, unattended approvals, allowed
  actions, spending, run limits and the CLI address; runtime, sandbox template and egress are shown
  to admins only.

Same day, after Zdeněk's look at it on zs-test: there is no Technical settings page at all. Everything
the panel does not show is changed by asking the agent in its chat (or by workflows), and
`/agents/build` and `/agents/settings` links open the agent's chat with its panel. The panel's Place
card is called **Where it belongs**, and the Responsibilities in About read **Responsible for**.

## Addendum, 1 Dec 2026: no agent templates

The product owner decided that agent templates go away completely. With `agent_builder_retired` on there
is no template gallery, no template pages or dialogs, no templates on the empty Agents page, no template
offer in a New agent's first message and no Save as template (the chat's `lifecycle: save_as_template`
is refused as `templates_retired`); template links open Agents. The "apply a template" route, CLI command
and MCP tool this design proposed were removed before shipping. The `/api/v1/agent-templates` routes go
with the builder in the follow-up PR.
