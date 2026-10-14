# Agnes

**In Agnes:** the whole product

Checkable answers from company data, within the access you control.

> **Status:** Available

**Requires:** see [What your organization provides](#provides).

- **You see only what you are granted**, and so does every AI tool you connect. [Governance, privacy and cost](p10-governance)
- **Answers you can check**, with declared sources and agreed definitions. [Metrics and business definitions](p03-trusted-numbers)
- **Your company runs it**, on the managed cloud or your own infrastructure. [Governance, privacy and cost](p10-governance)

Ask about your company's information and get answers you can check, hand recurring work to agents, and share results, all within the access your company controls.

```diagram
title: Where Agnes sits
kind: context
nodes: Company systems (Keboola, BigQuery, Databricks, Snowflake, Jira, SharePoint, MCP servers); Agnes (catalog, definitions, knowledge, skills, agents, artifacts, apps, access rules, audit); People; Their AI tools (web chat, Slack, Claude, ChatGPT, Cursor, Claude Code, Codex, CLI); AI model provider
edges: Company systems -> Agnes: data and documents; Agnes -> AI model provider: requests, key added on the server; Agnes -> Their AI tools: only what each person is granted; People -> Their AI tools: questions and tasks
caption: An admin connects your systems once. Each person, and each AI tool they use, gets only what that person is granted.
```

## What you can do {#can-do}

### Ask and find {#ask}

- **[Chat with Agnes](p01-ask-agnes)** · Admin turns on — Ask in plain language in the web chat or Slack; attach files, get charts back.
- **[Company data and access](p02-trusted-data)** · Available — Find the data you may use in the **Library**.
- **[Metrics and business definitions](p03-trusted-numbers)** · Available — Agreed meanings of "revenue" or "churn"; agents are instructed to use them, and Agnes warns, without blocking, when a query seems to break one.
- **[Company knowledge](p04-company-knowledge)** · Available — Company rules every agent knows, and documents searchable by meaning.

### Automate {#automate}

- **[Agents that work for you](p05-agents)** · Available — Build an assistant in conversation; run it from chat, on a schedule or by API, and share it. Needs the web chat.

### Share and build {#share}

- **[Publish and collaborate](p06-artifacts)** · Admin turns on — A document with one stable link, versions and passage comments.
- **[Data apps](p07-data-apps)** · Admin turns on — Describe a dashboard, form or small tool; Agnes builds and hosts it.
- **[Skills and plugins](p08-skills-and-plugins)** · Available — Write down once how your team works; your agents follow it.

### Use it your way and stay in control {#control}

- **[Connect your own tools](p09-your-tools)** · Available — Use Agnes from Claude, ChatGPT, Cursor, Claude Code, Codex or the terminal.
- **[Governance, privacy and cost](p10-governance)** · Available — Groups and grants, approvals, an audit log and cost per person.

### Experimental {#experimental}

- **[Agents that can pay](p11-agent-wallet)** · Experimental — An agent buys a paid data service within a budget a person set.
- **Call an agent** · Experimental — Talk to an agent by browser or phone. [Chat with Agnes](p01-ask-agnes)

### Help and getting started {#help}

- **Getting started** · Available — A checklist of your first steps.
- **Documentation** · Available — The user guide at `/documentation`; the chat answers "how do I…?" from it.
- **What's new** · Available — Release notes at `/whats-new`. Your admins' **News** page: Admin turns on.
- **Report a problem** · Admin turns on — Report from the Help menu, follow it in **My reports**. **Requires:** Postgres app-state.


## How it looks {#looks}

```screenshot
path: /chat
state: an answered question with a chart and the Sources row expanded, showing one table and one metric
crop: the answer card only, without the navigation rail
caption: Ask in plain language; the answer comes back with a chart and the numbers behind it.
```

```screenshot
path: /library
state: Knowledge tab with at least four data packages, a mix of "Agents can query this" and "Add to my agents"
crop: list area only, without the rail
caption: The Library shows what you may use, in one place.
```

```screenshot
path: /artifacts/<id>
state: a published report with one passage comment open and the version number visible
crop: document and comment panel, without the rail
caption: One link, the current version, and comments on the exact passage.
```

## Which should I use? {#which}

| | What it is for | Who maintains it | Whose access it uses |
|---|---|---|---|
| **Chat** | A question now, or exploring a topic | You | Yours. Shared conversation: only what all live participants can access together. |
| **Agent** | A recurring or focused job | Its owner | The owner's, possibly narrowed. Colleagues use the agent's access; row-level rules apply to whoever asks. |
| **Artifact** | A document people read, comment on and return to | Owner and Editors | Sharing decides who opens it. Live data shows everyone the same numbers or each reader their own rows. |
| **Data app** | A tool people click through or enter data into | Its owner | Owner mode: the owner's access. Viewer mode: at most what both viewer and owner may see. |

## What your organization provides {#provides}

- **Sign-in** through Google, Microsoft, Okta or another OpenID Connect provider, a Keboola stack, an email link or a password.
- **Data sources** an admin connects.
- **An AI provider key** on the server.
- **An admin** who decides who sees what and what is on; an **operator** sets up artifacts and data apps.

## Who it is for {#who}

Business users start with [Chat with Agnes](p01-ask-agnes), analysts with [Connect your own tools](p09-your-tools), admins with [Governance, privacy and cost](p10-governance), developers with the [technical deep dive](t-technical-deep-dive).

## What's new, September–October 2026 {#new}

Since September: Artifacts with live data (Admin turns on), agents started by signed webhooks (Admin turns on), a catalog of about 75 tool servers, a **Needs you** notification inbox and Codex support (Available), voice calls and agents that can pay (Experimental). Every change since 1 August, filterable by period and theme: [What's new in Agnes](whats-new).

## How to read the status {#status}

| Badge | Meaning |
|---|---|
| **Available** | On by default. It may still need a prerequisite. |
| **Admin turns on** | Off by default. An admin turns it on in **Server configuration**, or your operator does when the switch is locked; then the page says **Requires:** set up by your operator. |
| **Experimental** | Off by default and still changing. Turned on the same way. |

A **Requires:** line names what else a feature needs, such as Postgres, an AI provider key or a grant to your group.

## Learn more {#more}

- [Technical deep dive](t-technical-deep-dive); `/how-it-works` on your instance connects your AI tools.

<!-- sources: docs/product/product-pages/REVISION-1.md (names, badges, permission story); docs/product/product-pages/research/astra-review-1.md (sections 1, 2, 4, 6); app/switches.py (chat, artifacts, data_apps, voice_calls, wallet, onboarding on, news off, issue_reports off and PG-only; artifacts and data_apps editable=False); app/auth/providers/ and app/auth/sso_presets.py (google, microsoft, okta/generic OIDC, keboola, email, password); app/web/templates/_app_rail.html (Help menu: Report a problem, My reports, Documentation, What's new, News; Getting started); CHANGELOG.md 1.0.0–1.5.1 (2026-09-16 to 2026-10-08) and changelog.d/agent-voice-calls.md, agent-switchboard.md, artifact-cover-images.md (merged to main); app/user_docs/chats.md (co-drive); app/user_docs/artifacts.md (live data modes, present as slides); pages p01–p11 -->