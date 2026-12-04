# {{ brand }}

**In {{ brand }}:** the whole product

Checkable answers from company data, within the access you control.

> **Status:** Available

**Requires:** see [What your organization provides](#provides).

- **You see only what you are granted**, and so does every AI tool you connect. [Governance, privacy and cost](/features/governance)
- **Answers you can check**, with declared sources and agreed definitions. [Metrics and business definitions](/features/metrics)
- **Your company runs it**, on the managed cloud or your own infrastructure. [Governance, privacy and cost](/features/governance)

Ask about your company's information and get answers you can check, hand recurring work to agents, and share results, all within the access your company controls.

```diagram
title: Where {{ brand }} sits
kind: context
nodes: Company systems (Keboola, BigQuery, Databricks, Snowflake, Jira, SharePoint, MCP servers); {{ brand }} (catalog, definitions, knowledge, skills, agents, artifacts, apps, access rules, audit); People; Their AI tools (web chat, Slack, Claude, ChatGPT, Cursor, Claude Code, Codex, CLI); AI model provider
edges: Company systems -> {{ brand }}: data and documents; {{ brand }} -> AI model provider: requests, key added on the server; {{ brand }} -> Their AI tools: only what each person is granted; People -> Their AI tools: questions and tasks
caption: An admin connects your systems once. Each person, and each AI tool they use, gets only what that person is granted.
```

## What you can do {#can-do}

### Ask and find {#ask}

- **[Chat with {{ brand }}](/features/ask-agnes)** · Admin turns on [chat] — Ask in plain language in the web chat or Slack; attach files, get charts back.
- **[Company data and access](/features/company-data)** · Available — Find the data you may use in the **Library**.
- **[Metrics and business definitions](/features/metrics)** · Available — Agreed meanings of "revenue" or "churn"; agents are instructed to use them, and {{ brand }} warns, without blocking, when a query seems to break one.
- **[Company knowledge](/features/company-knowledge)** · Available — Company rules every agent knows, and documents searchable by meaning.

### Automate {#automate}

- **[Agents that work for you](/features/agents)** · Available [agent_profiles] — Build an assistant in conversation; run it from chat, on a schedule or by API, and share it. Needs the web chat.

### Share and build {#share}

- **[Publish and collaborate](/features/artifacts)** · Admin turns on [artifacts] — A document with one stable link, versions and passage comments.
- **[Data apps](/features/data-apps)** · Admin turns on [data_apps] — Describe a dashboard, form or small tool; {{ brand }} builds and hosts it.
- **[Skills and plugins](/features/skills-and-plugins)** · Available — Write down once how your team works; your agents follow it.

### Use it your way and stay in control {#control}

- **[Connect your own tools](/features/your-tools)** · Available — Use {{ brand }} from Claude, ChatGPT, Cursor, Claude Code, Codex or the terminal.
- **[Governance, privacy and cost](/features/governance)** · Available — Groups and grants, approvals, an audit log and cost per person.

### Experimental {#experimental}

- **[Agents that can pay](/features/agent-wallet)** · Experimental [wallet] — An agent buys a paid data service within a budget a person set.
- **[Call an agent](/features/ask-agnes)** · Experimental [voice_calls] — Talk to an agent by browser or phone. [Chat with {{ brand }}](/features/ask-agnes)

### Help and getting started {#help}

- **[Getting started](/documentation/getting-started)** · Available — A checklist of your first steps.
- **[Documentation](/documentation)** · Available — The user guide at `/documentation`; the chat answers "how do I…?" from it.
- **[What's new](/features/whats-new)** · Available — A timeline of what changed in {{ brand }}, by feature area and period; the formal changelog of your version stays at `/whats-new`. Your admins' **News** page: Admin turns on.
- **[Report a problem](/features/governance)** · Admin turns on [issue_reports] — Report from the Help menu, follow it in **My reports**. **Requires:** Postgres app-state.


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

Business users start with [Chat with {{ brand }}](/features/ask-agnes), analysts with [Connect your own tools](/features/your-tools), admins with [Governance, privacy and cost](/features/governance), developers with the [technical deep dive](/features/technical).

## What's new, September–October 2026 {#new}

Since September: Artifacts with live data (Admin turns on), agents started by signed webhooks (Admin turns on), a catalog of about 75 tool servers, a **Needs you** notification inbox and Codex support (Available), voice calls and agents that can pay (Experimental). Every change since 1 August, filterable by period and theme: [What's new in {{ brand }}](/features/whats-new).

## How to read the status {#status}

| Badge | Meaning |
|---|---|
| **Available** | On by default. It may still need a prerequisite. |
| **Admin turns on** | Off by default. An admin turns it on in **Instance settings**, or your operator does when the switch is locked; then the page says **Requires:** set up by your operator. |
| **Experimental** | Off by default and still changing. Turned on the same way. |

A **Requires:** line names what else a feature needs, such as Postgres, an AI provider key or a grant to your group.

## Learn more {#more}

- [Technical deep dive](/features/technical); **Set up your tools** on your instance's Home page connects your AI tools.
