# Data apps

**In Agnes:** Apps

Describe a dashboard, form or internal tool in chat, and Agnes builds it, hosts it next to your data and opens it only to the people you choose.

> **Status:** Admin turns on

**Requires:** set up by your operator (the apps runner and a separate web address for apps) · a **Data app authoring** grant to build apps · Postgres app-state for Viewer mode and app-owned tables

## Why it matters {#why}

Some questions do not end with one answer. A team wants to come back every
Monday, filter, click into an account, or submit data of its own.
Building that as a separate tool means hosting it, wiring up sign-in and
keeping a copy of the data in step with the company's access rules.

A **data app** is a small web application that Agnes hosts next to the data.
You describe it in chat, Agnes writes the code and shows a live preview, and
you publish when it looks right. The app has its own address, uses the same
sign-in as Agnes, and opens only for the people you share it with.

**Scenario.** A customer success lead asks: "Build a dashboard of weekly
active customers by region, with a date filter and a table of the top 20
accounts." Agnes opens a draft in a preview beside the chat. She asks for a
stacked bar chart and a CSV download, checks one figure against a report she
trusts, and says "publish". She shares it with the Customer Success group in
**Viewer** mode, so each manager sees only the accounts they may see.

**Data app or artifact?** A data app is an *application*: its own code runs
as a service, it can carry a workflow over several steps, and it can store
what people submit. When you need a *document* that people read, comment on
and approve, with versions and decisions, publish an
[artifact](p06-artifacts) instead. [Which should I use?](p00-front#which)

## What you can do {#can-do}

Badges describe each capability once data apps are on for your instance.

**Build from chat** · Available — Describe the data, the audience and the
interactions. Agnes writes the code, starts it and shows a live preview in
the conversation.

**Draft, then publish** · Available — Agnes always works on a draft. Nothing
reaches the live app until you say "publish", in this conversation or a
later one.

**Share with the right people** · Available — Only you, specific groups, or
everyone. Change it on the app's page or ask Agnes in chat.

**Choose whose access the app uses** · Available — **Owner** mode (the
default) shows everyone what your access allows: sharing the app publishes
that view. **Viewer** mode shows each person at most what both they and you
may see. Agnes warns before you share an owner-mode app broadly. Viewer mode
needs Postgres app-state.

**Collect data in app-owned tables** · Available — A form or survey app saves
submissions to its own tables. Rows are only added, each stamped with when
and by whom; the owner and admins query them like any other table. Needs
Postgres app-state.

**Sleep and wake** · Available — An unused app goes to sleep. The next visit
shows a short "starting" page and the app loads by itself.

**Link apps that run elsewhere** · Available — List a BI report or an
existing internal tool in the Library with the same sharing controls. Agnes
hosts nothing for a linked app.

**Find apps in the Library** · Available — Apps you own and apps shared with
you appear in the **Library**. The app's page lets the owner open, deploy,
stop, read logs and change sharing.

**Work from your own machine** · Available — Developers clone the code,
edit it locally, push and deploy.

## How it looks {#looks}

```screenshot
path: /chat
state: conversation where Agnes built a dashboard draft; preview pane open beside the chat showing a chart and a table
crop: full chat area including the preview pane
caption: Agnes builds a draft and shows it live in the conversation before anything is published.
```

```screenshot
path: /library
state: Library with the Data apps band showing 3+ apps, one owned, one shared, one linked external app
crop: Data apps band only
caption: In the Library, an Apps band lists your apps and the ones shared with you, next to everything else you can use.
```

```screenshot
path: /apps/detail/<slug>
state: detail page of a running app owned by the viewer, shared with one group, data mode Viewer
crop: page body without the rail
caption: The owner opens, deploys, stops and shares the app, and chooses whose access it uses.
```

```screenshot
path: https://<slug>.<apps-domain>/
state: the starting page shown while a sleeping app wakes up
crop: full page
caption: A sleeping app wakes on the next visit and loads by itself.
```

**Walkthrough.** Open a new chat and describe the app: the data, who will
use it, what they should click or enter. Look at the preview and ask for
changes in plain words ("add a region filter"). Compare one figure with a
report you trust. Say "publish", name the group that should see it, and
choose **Viewer** (each person their own data) or **Owner** (one shared
view). Colleagues find it in the Library, or you send them the app's own
link from its page.

## Who controls it {#controls}

| Who | What they decide |
|---|---|
| **Operator** | Turns data apps on: runs the apps runner and gives apps their own web address. Sets instance limits, by default 3 apps per person and 30 minutes before an idle app sleeps. |
| **Admin** | Grants **Data app authoring** to the groups that may build apps (admins have it automatically). Sees and manages all apps. |
| **Author** | Creates, previews, publishes, stops and deletes their own apps; shares them; chooses Owner or Viewer mode. |
| **Viewer** | Opens apps shared with them. Needs no building permission. |

- **Owner mode is publication.** Everyone who opens the app sees what your
  access allows. Switch to Viewer before sharing broadly if that is not
  intended; changing the mode restarts the app.
- Stay in Owner mode when everyone should see the same comparison, such as
  all teams side by side; Viewer would show some people fewer rows.
- In Viewer mode the app's code receives the viewer's rows. Publish Viewer
  apps only from authors you trust.

---
*Below: for builders*

## How it works {#how}

```diagram
title: Hosted data app
kind: flow
nodes: Author (chat, CLI); Agnes API (registry, git); App git repository; Apps runner; App container; Ingress proxy; Viewer; Agnes data API
edges: Author -> App git repository: push code; Author -> Agnes API: deploy; Agnes API -> Apps runner: container spec; Apps runner -> App container: start, stop, sleep; Viewer -> Ingress proxy: https://<slug>.<apps-domain>/; Ingress proxy -> App container: request + signed viewer header; App container -> Agnes data API: queries with owner token or viewer token
caption: Agnes keeps the registry and the code; a separate runner starts the container; every visit passes an access-checked proxy.
```

**Registry and code.** Each app is a row in the `data_apps` registry (owner,
repository, limits, sleep state). A hosted app's code lives in a git
repository Agnes keeps for it, or in an external repository Agnes clones.
The app follows the runtime and repository layout of Keboola's Data Apps
(`keboola-config/`), so a Python or JavaScript app such as a Flask or Dash
dashboard, or a static single-page app, runs as is.

**Deploy.** Deploying moves the app's live branch to the latest commit,
builds a container spec and hands it to the **apps runner**, a separate
service and the only process allowed to start containers. It accepts only an
allowlisted image and fixed mounts. In chat, Agnes builds on a draft branch
and shows it through a short-lived, per-app preview grant; publishing moves
the draft's code to the live app.

**Address and isolation.** Each app is served from its own origin,
`https://<slug>.<subdomain_base>/`, and that is the URL `agnes app open`
prints and the app's page links to. Apps run author-written JavaScript, so
on the main Agnes origin they would share the viewer's session; Agnes
therefore refuses to serve `/apps/<slug>/` on the main origin
(`403 data_app_same_origin_disabled`). Two exceptions: the in-chat preview,
and an operator who sets `data_apps.allow_same_origin` for trusted authors
only. Both `data_apps` and `data_apps_allow_same_origin` are `editable=False`
in `app/switches.py`: the operator enables the `apps` Compose profile, sets
`data_apps.subdomain_base` and a wildcard DNS name, and the `data_apps`
settings section is locked in `/admin/server-config`.

**Access.** Every request passes an ingress proxy that checks the viewer's
access like any other Agnes resource and wakes a sleeping app. An
idle-reaper job puts unused apps back to sleep.

**Identity and data.** The proxy adds a signed `X-Agnes-Viewer` header (who
is looking, valid 5 minutes). The app reads Agnes data as an API client,
never from mounted files. In **Owner** mode it uses a token scoped to the
owner, rotated on every deploy. In **Viewer** mode the proxy also adds a
short-lived viewer token; access is the owner's grants intersected with the
viewer's, evaluated on every request, and row-level access policies bind to
the viewer. That token works only on the data read routes.

**App-owned tables.** Appended rows land as Parquet under the same contract
as any server-side table (`app_<slug>_<table>`), readable by the owner and
admins. Schemas only grow; a type change or a removed column is refused.

## Build on it {#build}

### Example: deploy an app and share it per viewer

**Prerequisites.** Data apps are on with an apps domain configured; you have
**Data app authoring**; you are signed in with the CLI
(`agnes auth login --server https://<your-agnes>`); app code in the
`keboola-config/` layout.

```bash
agnes app create regional-dashboard "Regional dashboard"
agnes app git-credential regional-dashboard      # prints a clone URL with a push credential
git clone <clone-url> regional-dashboard && cd regional-dashboard
# add the app code, commit
git push
agnes app deploy regional-dashboard --wait
agnes app set-identity regional-dashboard viewer
agnes app share regional-dashboard --group "Customer Success"
agnes app open regional-dashboard
```

Expected result: `create` prints `Created: slug=regional-dashboard` and a Git
URL; `deploy --wait` returns `State: running  deployed_sha=<sha>` once the
app passes its health check; `open` prints
`https://regional-dashboard.<apps-domain>/`.

**Typical error.** `agnes app share regional-dashboard --everyone` on an app
still in Owner mode is refused with a message that every viewer would see
the owner's row-level slice. Switch to Viewer first, or retry with
`--confirm-broad-share` if one shared view is intended (the confirmation is
audited). A deploy that starts but never serves ends in state `error`; read
`agnes app logs regional-dashboard`.

### Reference

**CLI** (`agnes app`): `list`, `show`, `create`, `link`, `deploy`,
`git-credential`, `open`, `logs`, `stop`, `delete`, `share`,
`set-identity`, `set-description`, `draft create|delete`,
`tables list|show|declare|append|delete`.

```bash
agnes app draft create <slug>
agnes app tables declare <slug> responses --column q1:VARCHAR --column score:INTEGER
agnes app tables append <slug> responses --row '{"q1": "yes", "score": 4}'
agnes app link <slug> "Sales BI report" --url https://bi.example.com/report
```

**REST** (base `https://<your-agnes>`, header `Authorization: Bearer <PAT>`):

```bash
curl -X POST https://<your-agnes>/api/data-apps \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"slug": "regional-dashboard", "name": "Regional dashboard"}'

curl -X POST https://<your-agnes>/api/data-apps/regional-dashboard/deploy \
  -H "Authorization: Bearer $AGNES_TOKEN"

curl -X PATCH https://<your-agnes>/api/data-apps/regional-dashboard \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d '{"data_identity": "viewer"}'
```

Other routes: `GET /api/data-apps`, `GET /api/data-apps/{slug}`,
`/{slug}/stop`, `/{slug}/logs`, `/{slug}/readiness`, `/{slug}/drafts`,
`/{slug}/git-credential`, and app-owned tables under
`/api/data-apps/{slug}/tables/{table}` (`PUT` to declare, `POST .../rows` to
append). Sharing goes through `/api/sharing/data_app/{slug}`.

**MCP** (Agnes MCP connector and the chat sandbox): `data_app_create`,
`data_app_create_draft`, `data_app_preview`, `data_app_deploy`,
`data_app_get`, `data_app_logs`, `data_app_share`, `data_app_share_get`,
`data_app_set_data_identity`, `data_app_table_declare`,
`data_app_table_append`, `data_app_tables_list`, `data_app_link`.

## Extend it {#extend}

- **Your own app code** — any app in the runtime's repository layout; push
  it to the app's repository and deploy.
- **App-owned tables** — declare tables in the repository's
  `agnes-config/tables.json`; they are applied at deploy and only grow.
- **Viewer identity in your code** — read the signed `X-Agnes-Viewer` header
  to know who is looking, and forward the viewer token as a bearer token to
  query as that person.
- **Authoring skills** — the built-in `data-app-builder` plugin (skills
  `dataapp-development`, `agnes-data-apps-extras`) teaches Claude Code and
  other assistants to build and deploy Agnes data apps.
- **Linked apps** — catalogue any external tool next to hosted apps, with
  the same sharing.

## What's next {#next}

No further data-app work is recorded as designed and not yet shipped.

## Learn more {#more}

- User guide: [Data apps](/documentation/data-apps)
- [Which should I use?](p00-front#which) — chat, agent, artifact or data app
- [Chat with Agnes](p01-ask-agnes) — the chat that builds and previews apps
- [Company data and access](p02-trusted-data) — data packages and the catalog apps read from
- [Publish and collaborate](p06-artifacts) — when you need a document with versions, comments and decisions
- [Skills and plugins](p08-skills-and-plugins) — the `data-app-builder` plugin
- [Governance, privacy and cost](p10-governance) — groups, grants and row-level access policies
- [Technical deep dive](t-technical-deep-dive) — apps runner, ingress proxy, container hardening

<!-- sources: app/user_docs/data-apps.md, .claude/rules/hosted-data-apps.md, docs/architecture.md (Hosted Data Apps), config/instance.yaml.example (data_apps section), app/switches.py (data_apps and data_apps_allow_same_origin: editable=False with lock_reason), app/api/data_apps.py (_CONFIG_DEFAULTS: max_apps_per_user 3, default_idle_timeout_s 1800, subdomain_base; _app_url), app/api/data_apps_proxy.py (_same_origin_serving_refused, data_app_same_origin_disabled), app/api/data_apps_git.py, app/api/data_apps_tables.py, app/resource_types.py (DATA_APP_AUTHORING), cli/commands/data_apps.py (command list, create/deploy/open output, broad_share_needs_confirmation, app_failed_to_start), app/api/mcp/foundation_tools.py, src/_builtin_marketplace/plugins/data-app-builder, docs/product/product-pages/REVISION-1.md -->
