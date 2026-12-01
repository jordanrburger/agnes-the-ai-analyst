# User-facing pages

Every page a signed-in (non-admin) user can open. Format: path — what the
user sees there, and when to send them.

## Rail destinations

- `/chat` — a new conversation with you. The empty state is the landing
  dashboard: greeting, composer, task-starter suggestions. With Home on, the
  way in is the "Ask or search" field in the navigation (⌘K or ⇧⌘O):
  its first row starts a new chat, and typing a question asks it right away.
- `/chats` — every conversation the user has had: tabs (Active, Pinned,
  Shared, Archived, All), search, filter, ordering under Display, rename,
  pin, bulk cleanup. "Where did our conversation from last week go?"
  → here. *Archive* (also the only removal the "⋮" menu offers in the rail
  and on `/chat`) takes a conversation out of the list but keeps it:
  the *Archived* tab shows it and *Restore* brings it back. *Delete*, offered
  only on this page, removes it and every message in it for good.
- `/library` — what the agents know: data, files, memory and definitions.
  Tabs **Data**, **Files** and **Memory**, with **Definitions** as a link to
  the side; it opens on the first tab that holds something (usually Data). A
  search with no matches on one tab lists the tabs that have matches, plus
  Definitions and Plugins. A row opens a details panel beside the list. Skills, plugins and
  connections are on `/plugins`, hosted apps on `/apps`, agent templates in
  the Agents page's *Templates* view (with the simple agents list on: **+**,
  then **Start from a template**). What the Library holds depends
  on the instance's `named_browse_destinations` switch. **Switch off
  (default):** everything above, and an old `/library?view=skills`,
  `?view=connections` or `?section=skill|plugin|mcp_source` link forwards to
  `/plugins`. **Switch on:** the Library holds only the
  user's files, generated outputs, collections and hosted data apps; the
  other kinds live on the three named pages below, an old
  `/library?section=…` link forwards to the right one, and a connection link
  (`/library?view=connections…`) opens Settings › Connections. Either way: the
  *Agents use it* filter (in the Filter menu) narrows the list to *Added*,
  *Always on* or *Not added*, and each row's *Add* button subscribes it. The *Add*
  menu is the same on every tab: upload files, and for admins connect a data
  source and new data package (Files also has *New folder*).
  Rows open detail pages:
  a collection at `/library/{slug}`, a single file at
  `/library/{slug}/f/{file_id}`, a table at `/catalog/t/{table_id}`
  (schema, sample rows, query mode), a data package at
  `/catalog/p/{slug}`, a recipe at `/catalog/r/{slug}`, a memory domain at
  `/memory/d/{slug}`, a hosted data app at `/apps/detail/{slug}` (opened inside Agnes at
  `/apps/view/{slug}`).
  A collection's own page is also where its OWNER (or an admin) manages it:
  *Edit details* renames it and rewrites its description, *Delete* removes it,
  and each file row has its own delete. A collection fed by a source
  connection shows "managed by …" instead — its name and content come from
  that source. Renaming never changes the `/library/{slug}` URL. On a
  collection fed by SharePoint, searching for a folder path the collection
  shows (for example `Projects/Aurora`) adds a **Reindex folder** button and
  a **Files up to date as of** time: any reader can bring that one folder up
  to date there, without an admin, while the background sync lags or is stuck.
  Pasting the folder's SharePoint link into that search box does the same for
  a brand-new folder the collection does not show yet.
- `/apps/view/{slug}` — a hosted data app opened inside Agnes with the left
  menu kept, from **Open in Agnes** in the app page's menu. An app with an app
  address of its own opens there for anyone who can open it; an app on the
  shared address opens inside Agnes only for its owner, and anyone else gets
  **Open in a new tab**. An app that declares tabs shows them as tabs
  (`?tab=`). The **...** menu pins the app or the tab to the left menu
  (**Pinned** group, per person, at most 12). The **Ask** bar at the bottom
  asks Agnes about the app and tab, and the answer opens in a side panel; it is
  disabled, with the reason, until the app's agent access is on and synced.
  Each part is behind its own switch and absent while it is off.
- `/plugins` — what the agents can do, in three tabs: **Skills** (the
  default), **Plugins** (bundles of skills) and **Connections** (other tools;
  some need the user's own sign-in). Each row has one button: *Add* / *Added*
  for a skill or plugin (*Always on* when an admin requires it), *Sign in* /
  *Reconnect* for a connection that runs as the user (it opens the sign-in
  panel; a plugin's panel lists the skills it includes). Rows stay in place
  whether added or not; *Filter → Agents use it*
  narrows to what is added. Each skill or plugin carries a mark: *Verified*
  (published or checked by the organization), *You*, or the author's name;
  verified ones come first. Connections group into *Needs your sign-in* and
  *Ready to use*. The header button follows the tab: *Build a skill*, *Build a
  plugin*, or (admins) *Connect a tool*. A row opens a details panel
  (a connection's panel is where the user signs in). The *Add* menu builds a
  skill (opens `/skills`) and, for admins, connects a tool
  (`/admin/mcp-sources?add=1`). "Where do I sign in to Linear?" or "where do I
  find a skill to add?" → here.
- `/marketplace` — (only when `named_browse_destinations` is on; otherwise
  it forwards to Plugins) skills, plugins and agent templates in one
  place, under two tabs: **Verified** — published or verified by the
  organisation — and **Community** — shared by other users. "Where do I find
  a skill / plugin to add?" → here. *Build your own* opens the builder at
  `/skills`.
- `/data-packages` — (switch on; otherwise forwards to the Library's Data
  packages band) the governed data packages the user can query, plus the
  recipes — prepared analyses — that run on them. Rows open `/catalog/p/{slug}`
  and `/catalog/r/{slug}`.
- `/memory` — (switch on; otherwise forwards to the Library's Memory band)
  the corporate-memory domains the user can draw on. Rows open
  `/memory/d/{slug}`, which lists the active memory items in that domain
  that reach the user (title, text, revision) — read-only, no vote or
  dismiss. With corporate memory off (`corporate_memory_v2`, the default)
  every domain is empty and no memory reaches the agent.
- `/knowledge` — (only when the `knowledge` switch is on, off by default;
  otherwise it does not exist and answers 404) what the company knows, in one
  place with three tabs: `/knowledge/definitions` (metrics, glossary terms,
  ready answers and semantic models), `/knowledge/decisions` (the company decision log, needs
  company decisions on) and `/knowledge/memory` (the memory domains). Admins
  also get `/knowledge/score`, Brain Score (needs the `brain_score` switch, on
  by default): sets of questions asked as real people, each run's score, a
  question × person grid and a diagnosis for every miss;
  `/knowledge/score/{set_id}` opens one set. The
  rail gets a Knowledge row after Library and the Decisions row goes away; the
  Library keeps data and files. With the switch on, the old index addresses
  forward: `/memory` (also with named browse destinations on) to
  `/knowledge/memory`, `/semantic-layer` without a `tab` to
  `/knowledge/definitions`, and `/decisions` to `/knowledge/decisions`, each
  keeping `?q=`, `?sel=`, `?entity=` and `?from_chat=`. Detail pages stay where they were: `/decisions/{id}`,
  `/decisions/new`, `/decisions/requests…`, `/semantic-layer/{slug}`,
  `/memory/d/{slug}`.
- `/agents` — the user's agents as a list; picking one opens the
  conversation with it beside the list. The *Needs you* view lists agents
  with a scheduled run that failed, asked a question or is stuck; the
  *Scheduled* view lists agents with schedules by their next run (Late, Due
  now, Running now). Scheduled runs show up as cards in the agent's
  conversation with one next step (Run again, Answer, Allow the tool it
  needed, Run details). The agent's panel has a *Runs* tab: its schedules,
  each with Run now, and its run history, filterable by schedule; a run opens
  there with what happened and its transcript. A run stuck for over an hour
  can be stopped on the agent or dismissed on the run. Run outcomes need the
  Postgres app-state backend. Where the admin switched on the simple agents
  list (`simple_agents_list`), there are no views or Templates tab: the list
  starts with Agnes (her own lasting conversation, never among Chats), then
  the user's agents by their newest message or finished run (a settings
  change doesn't move one), each with a one-line preview of its last
  message, an unread dot until it is opened, and a separate mark when it
  needs them; the ⋯ menu or a right-click holds Mark as unread, Rename and
  Delete, **+** asks only for a name, and a magnifier opens search.
- `/agents/build` — the agent builder (where the instance still has it): create a named, scoped agent over the
  user's own stack — identity, knowledge, capabilities, surfaces,
  schedules, boundaries. The model and other boundaries are admin-set
  (shown read-only); issuing a PAT for calling the agent as an API happens
  via the `agnes agent` CLI or the API, not on this page. When voice calls
  are on, an agent that takes calls shows a *Call* button on its card, and
  the owner's configuration pane has *Voice calls* (on/off, voice, language,
  the phone number that reaches it, this month's usage) and *Instructions
  from artifact* (follow an artifact's latest version instead of the typed
  prompt; lists the artifact's Editors).
- Where the instance retired the agent builder there is no builder or
  settings page: `/agents/build` and `/agents/settings` open the agent's
  chat (`/agents?open=<agent id>`). **+** on `/agents` creates a *New
  agent* at once that asks for its job and names itself after it. The
  agent's side panel sets it up (name, what it's for, instructions, what it
  works with, schedules, where you reach it, Admin tools), and everything
  else is changed by asking the agent in its chat. There is no *Save as
  template*.
- `/agents/schedules` — an old address that now opens `/agents`; there is
  no separate schedules page. Schedules are added and edited in the
  agent's side panel (or in the builder where it still exists).
- `/home` — the landing hub. For a user whose workspace is not set up yet
  it walks through the install; once onboarded it is a shortcut hub.
- `/artifacts` — every Artifact (self-contained HTML/Markdown
  document published at a stable link) the user can open, in tabs: *All I
  can see*, *My work*, *Sent to me*, *Watching*, *All on instance* (admins)
  and *Trash*, plus views the user saves from the current filters. A search
  box, a *Filter* menu (status, data, owner, agent, topic, tags, access,
  edited, comments) and *Display* (Grid, the default, or List; ordering,
  grouping and which fields show). Selecting a row opens its details beside
  the list (versions, sharing, tags, settings); ticking several offers bulk
  actions. *New artifact* uploads a file or pastes Markdown; the ⓘ beside the
  title opens *What can artifacts do?*, six situations with a prompt to copy;
  *My watches* opens `/me/artifact-watches`. Its *Systems* tab
  (`/artifacts?view=systems`; the old `view=design-systems` and
  `view=content-systems` links open it too) lists three collapsible groups.
  *Design systems* are the versioned token/component bundles every signed-in
  user can browse; selecting one opens its details beside the list (a prompt
  for the agent, *Use in new artifact*, the style guide). *Document types*
  (how a document is composed) and *Writing styles* (how its sentences are
  written) are the content systems, built-in and Store ones. The tab's *New*
  menu has *New design system* (a prompt for building one with an agent, or
  an empty one) and *Add content system*; admins also get *Add examples*
  (the starter design systems and the worked examples). Selecting
  one opens its details beside the list (good fit / not a fit, outline or
  limits, *Copy chat prompt*, *Use in new artifact*), with a full guide at
  `/artifacts/content-systems/{slug}` (a worked example only for built-in
  document types, not Store ones). *Add content system* opens a prompt to
  give an agent. An
  artifact's full page is `/artifacts/{id}`, opened from its details or its
  row menu — link (copy/rotate/password), People & access (the
  Reader / Commenter / Editor roles, who may comment and who sees the
  comments), versions with pin/delete, the Comments panel (passage and
  document comments, marked addressed in a version), Lifecycle (Draft /
  Final) and trash/restore/purge, all rendered by the caller's role. Off by
  default (`artifacts.enabled`); the rail entry is hidden and these pages
  redirect home when the feature is off. A `.html` or `.md` chat file or
  Library file also has its own *Publish* action that lands here.
  A Page of a Space has its own review screen on the reader host
  (`/p/{share_id}/pages/{page_id}/review`, or `/v/{n}/review` for one version),
  opened from *Comment* in the Page's reader menu: select a passage to comment,
  reply and change a comment's status, with each comment kept on that Page and
  version and its original quote shown as present, repeated or gone in the
  version being viewed. It exists only while the `artifact_knowledge_spaces`
  and `artifact_space_reader` switches are on.
- `/artifacts/sheet/{id}` — the Sheet editor: a Sheet's one shared draft as a
  spreadsheet with formulas, edited by everyone with edit access, then
  *Publish* to make it the version readers see as a read-only table they can
  download as xlsx. Reached from *Edit sheet* on the Sheet's page; a new Sheet
  comes from *New → New sheet* on `/artifacts` (empty, or from an .xlsx file).
  Only while the `artifact_sheets` switch is on.
- `/artifacts/access-requests/{request_id}` — answering one access request:
  who asks, their message, a Reader / Commenter / Editor choice and *Share* or
  *Decline*. Opened from the owner's request email (*Share as …*, *Decline*),
  the Inbox item or the chat message; opening it changes nothing, only the
  button does. Only the artifact's owner or an Admin who can share it sees it,
  and only while the `artifact_quick_share` switch is on (otherwise not found).
- `/artifacts/{id}/ask` — "Ask Agnes" for one artifact: the document
  framed on the left, a companion chat grounded in it on the right. Opened
  from the artifact's *Ask* button or the reader menu's *Ask Agnes*; only
  offered when the instance switch `artifacts.chat.enabled` is on and an
  Editor turned chat on for that artifact. *Select: Text* stages a
  highlighted passage as a chip that rides along with the next question;
  `?v=N` asks about an older version (a new conversation per version).
- `/artifacts/{id}/actions/{action_id}` — the action page of a report that
  declares actions, opened from the report's own action button in a new tab
  (only when the instance switch for report actions is on). It shows the agent
  and the tools it may call, then the frozen task and numbers after *Prepare*;
  *Confirm and run* starts the agent, and the page follows the run, shows the one
  change the agent asks to make with every detail and takes *Allow* or *Deny*.
  The finished run (and its link) is reopened from the inbox notice at
  `?run=<run id>`. A report opened at an older version gets a "report changed"
  notice with a link to the latest.
- `/me/artifact-watches` — the artifacts the user watches and the delivery
  channels (their URL or their agent) change digests go to: test, pause or
  remove a channel, add a new one, and stop watching an artifact.
- `/people` — **People**, one page with two tabs picked by `?view=`: `chart`
  (the default, and the last tab is remembered; a phone opens the list) is the
  reporting lines, who reports to whom across the company as a tree of cards,
  from the top or from one lead (`?from=`), with an agent under the person who
  answers for it and units an agent leads drawn as a frame; `list` is who is who,
  what they answer for and the agents they run — search finds a colleague by name,
  title or a line of their Job Description ("Who handles payouts?" → here). Both
  tabs share the views (Everyone, My unit, Leads, Agents) and a Unit filter that
  also lists *Not in the directory* on the list. Opening a person or an agent
  on either tab shows a side panel (`?person=` / `?agent=`); Back closes it. An
  old `/people/list`, `/people/units` or units link lands in the right tab. Only
  on an instance with the People section on.
- `/people/{id}` — a person's page: their title, whom they report to, what
  they answer for, their team, the agents of theirs the user may run, and
  *Report a correction* when something is wrong. Opened from a row on People.
- `/people/groups` — **Groups**, in the People menu: the access groups the user may see, each with its origin and how many people are in it; a click opens the group. Groups that are protected, belong to service accounts or are kept out of the listing by the People settings do not appear, and an admin with admin rights active sees an unlisted group marked Unlisted. Only on an instance with the People section on.
- `/people/groups/{id}` — one group's page: its label, origin and description and the people in it, searchable by name, email, title or unit. Reached from a group chip on a person's panel, profile or card preview; the org chart's **Group** view lights up the same people.

## Data & semantics

- `/semantic-layer` — **Definitions**: the organization's metrics, glossary
  and the semantic models they are projected from, in three views of one
  page. Metrics and glossary terms are listed whether or not a document
  backs them (`?tab=all_metrics`, `?tab=all_glossary`); the models view
  lists the stored documents, each opening at `/semantic-layer/{slug}` and
  each object at `/semantic-layer/{slug}/{object_id}`.
  "What is our canonical MRR?" → the metrics view (or
  `agnes catalog --metrics` in chat).
- `/semantic-layer/new` — author a semantic model: tell a conversation which
  tables it should describe and it drafts datasets, columns and metrics for
  you, grounded in what is actually registered here — it never invents a
  table path or a column name. The panel on the right is the real
  configuration, always hand-editable. Reached from the **+ New model** card
  on Definitions. An admin's model publishes straight away; anyone else's is
  submitted for an admin to review, and the button says which before you
  press it. Available to non-admins only while the Studio surface is on —
  the page says so when it is not.

## Skills, plugins & the store

- `/skills` — the Builder: author a skill, plugin, or agent template in the
  browser and publish it to the store.
- `/store/new` — upload a ready-made plugin ZIP to the store.
- `/store/examples` — example plugins to copy the shape from.
- `/marketplace/guide/curated` — authoring guide for curated marketplace
  repositories.
- `/marketplace/guide/flea` — guide for community (flea-market) submissions.
- `/marketplace/format-guide` — reference for the marketplace metadata
  format.
- `/admin/studio` — the Studio authoring surface for corporate-memory
  content. Despite the URL prefix it is open to every signed-in user — but
  **hidden by default** (`studio.enabled`): it redirects home unless the
  instance turned it back on, and the builders (`/plugins` → *Add*) are
  the supported way in.

## Account & help (user menu)

- `/settings` — Settings, one place for personal things, with a side nav:
  `/settings/profile` (name, email, password, member since, role, linked
  identity), `/settings/notifications` (notification channels and, when voice
  calls are on, *Phone numbers* — a phone call to an agent is accepted only
  from a registered one — plus *Recent phone calls* with *I did not make this
  call*), `/settings/connections`, `/settings/memory`, `/settings/access`
  (group memberships, effective access, table rules, *Agent approvals*
  (how much agents may do without asking) and, for admins, the
  admin-mode switch) and `/settings/api` (personal access tokens and
  session troubleshooting).
- `/auth/password/change` — self-serve password change (Settings › Profile →
  *Change password*); only for password accounts, not SSO.
- `/auth/email/verify` — where an emailed sign-in link opens: it shows the address, and
  *Sign In* finishes the sign-in. Opening the link alone does not sign anyone in.
- `/me/activity` — the Activity center (user menu → *Your activity*; a rail row when
  `named_browse_destinations` is on and Home is off): a "Your activity" strip — active days,
  sessions, tools per session, data read, 5/10/20-day milestones, their own
  prompt counts — over 7/30/90 days (`?days=`), then the Sessions, Token
  usage, Data access and Sync activity tabs. When the admin has turned on
  `activity_leaderboard`, a "friendly competition" section ranks people by
  tokens used (then prompts, then active days) with per-team
  tokens and participation; it never shows anyone's prompt text. Unless the
  admin turned off `activity_skills`, it adds a Skills section: the
  most used skills with their author (only skills at least 3 people used in
  the period), and new and updated skills per week with the top contributors.
  A person who can read the Claude Enterprise tables also gets "Claude
  Enterprise (seat)": tokens and requests by product over the rows their row
  rule allows (their own, or everyone's), with Claude Code shown for reference
  and left out of the total, and a seat activity section when they can read the
  engagement table. With the leaderboard on and more than their own row
  readable, the leaderboard adds each person's seat tokens outside Claude Code
  to their tokens, with a Claude Enterprise badge.
- `/me/admin-changes` — Admin changes by your chats (Activity center ⋯ → *Admin changes by your chats*, the *details* link on a "Changed with your admin rights" row in a chat, and for admins the Audit log page's ⋯; only when admin changes from a chat are available): every admin change their own web chats made or asked for, newest first, with the time, the category and its policy (runs at once or asks first), the state (Ran, with the server's answer when it refused; Waiting for you; Not run; Expired; Did not complete), what it changed and the conversation. They decide a waiting change on its card in that chat, not here. "What did my chat change with my admin rights?" → here.
- `/me/personal-agent` — Your artifact agent (Settings › Notifications → *Open artifact agent* opens its conversation, or this page; when the personal artifact agent is on): whether the agent is waking or paused, this month's spend against its allowance, the standing rules it follows, its latest wakes, and the daily digests of what it parked and what it left alone, each with Report a missed change. Also the digest time, time zone, automatic following and pause or resume. `?digest=<id>` opens one digest.
- `/me/knowledge-repository` — Your repository (when Personal Knowledge Repositories are on for them): the hosted copy of their Scout vault, its last push and how many Agnes commits wait to be pulled. With Shared Areas on, it lists what they share and with whom (folders and notes, people, groups and their members, note counts, private notes left out, stops), who was shown which shared note and when (read, or shown in a search, never what was searched), and **Stop sharing** for everyone or one person, in force from the next read. Agnes only stops a share; sharing more is `scoutctl kb share` in their vault.
- `/inbox` — their Inbox: access requests on their artifacts, mentions, shares, watch answers, schedules that need them and similar, each with why they got it; selecting one opens the page where they act beside the list (newer pages render right there, others show a summary with Open page); filter by type; mark updates as read. Only on instances whose app state runs on Postgres.
- `/me/issues` — the reports they've filed with "Report a problem" (Help menu →
  *My reports*): status, replies and age at a glance, and a detail
  view with the auto-captured context, the screenshot when there is one, and
  the comment thread to follow up on. "Where did my bug report go?" → here.
  Same gate as the button itself — only on a Postgres-backed instance.
- `/mcp-connect` — mint a token and connect an external AI client over MCP.
- `/connect` — *Use <brand> in your AI tool*, when the admin has turned on
  the `connect_page` switch: one short setup page with a tool picker at the
  top (**Claude**, the recommended choice for claude.ai and the Claude
  desktop app; **Claude Code**; **Other tools** for Codex, Cursor, VS Code and
  ChatGPT; **Terminal** for the `agnes` CLI and login token), three numbered
  steps per tool, a picture of where to click, example questions and a
  *Having trouble?* section. While the `mcp_connector_ui` switch is off,
  Claude and ChatGPT, which reach the server from their vendor's cloud, are
  not offered there or on `/home`. `?tool=<id>` preselects a tool (`?tool=cli`
  opens Terminal). With the switch on, the Help menu entry, the Getting
  started step, a new person's first sign-in and old `/home#connect`,
  `/home#cli`, `/home?tool=` and old connector links all lead here.
  With it off, `/connect` sends people back to `/home#connect` and the
  `/home` section below owns setup.
- `/home` → **Set up your tools** (the setup place while `connect_page` is
  off) — owns the "connect an AI client"
  walkthrough: the **Connect your AI tool** tab (`#connect`) has the connector
  URL and a guide per tool, and the **Terminal & data agent** tab (`#cli`) is
  where a user gets their login token onto a machine: step 1 mints one and
  copies a line that writes `~/.agnes/token`, step 2 hands the rest to Claude
  Code. Send anyone asking "how do I set up the CLI / a second machine / where
  is my token" to `/home#cli`.
- `/setup-advanced` — advanced install paths for the local `agnes` CLI
  workspace.
- `/whats-new` — what changed in the build this instance runs, newest release
  first: each change's lead sentence with its detail one click away, a
  release's first 15 changes with the rest behind "Show more", breaking and
  removed changes labelled; changes not yet in a numbered release open the
  page as "This build". Linked from the version in the page footer and from
  the Help menu ("What's new"). Send anyone asking "what's new / what
  changed / did X ship yet" here.
- `/features` — **Agnes features** (Help menu), shown only when the instance
  turned `features.agnes_features` on; otherwise it answers 404 and Help keeps
  *Documentation*. Plain-language product tour: an overview of every feature
  area, one page per area under `/features` (chat, company data, metrics,
  company knowledge, agents, artifacts, data apps, skills and plugins, your
  own tools, governance, the experimental agent wallet) and one technical
  article. Each capability shows whether it is on for this instance. Send
  anyone asking "what can Agnes do / which tool should I use / is X available
  here" to the overview, then the feature page.
- `/features/whats-new` — the timeline of what changed in Agnes, by feature
  area, last 30 days by default with other periods, theme and highlight
  filters and a weekly histogram; each entry links to the feature page that
  explains it. Same switch as `/features`. `/whats-new` stays the formal
  changelog of the running build.
- `/news` — in-app news and announcements. **Hidden by default**
  (`features.news_enabled`) — it redirects home, and the Help menu shows no
  News item, unless the instance turned it back on.
- `/documentation` — the product's user documentation (Help menu →
  *Documentation*): getting started, asking good questions, finding data,
  metrics, connecting tools, the CLI, agents, skills, privacy,
  troubleshooting and an admin guide, with a search box. Each page lives at
  `/documentation/<slug>`; pages for a feature this instance has switched off
  are not listed. Read a page yourself with `documentation_get` (or `agnes
  docs show <slug>`) before answering from it, and link the page.
- `/documentation/api` — the REST API guide; interactive Swagger lives at
  `/docs` and the reference at `/redoc`.
- `/teams/bind` — confirms linking the user's Microsoft Teams account to
  their account here, from the one-time link the Teams bot sends in a Teams
  chat: it names the Teams account and links it on "Link my Teams account".
  A link works once and for 10 minutes; for a used or expired one, send the
  user back to the Teams chat for a new link. Exists only where the Teams bot
  is turned on.
