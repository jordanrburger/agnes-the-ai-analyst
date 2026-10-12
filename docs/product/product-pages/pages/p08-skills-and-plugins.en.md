# Skills and plugins

**In Agnes:** Library, Marketplace, Store

Write down once how your team does a thing, and every agent you use follows it: in the web chat, in Claude Code, in your own agents and in other AI tools connected to Agnes.

> **Status:** Available

## Why it matters {#why}

Every team has procedures an AI assistant cannot guess, such as which tables a churn analysis must use. Kept in personal notes, they are re-explained in every chat and drift apart. Agnes gives them one governed place.

**Skill or plugin?**

- A **skill** is one written procedure: when to use it and the steps to follow. An agent loads it when a task calls for it, or you pick it by name.
- A **plugin** is a package installed in one step. It can bring several skills, agent templates, commands, helper scripts or connections to other tools.
- An **agent template** is a ready-made role and instructions for an agent. It carries no data access of its own.
- A **connection** brings tools from another system, such as a ticket tracker, so agents can call it.

**Scenario.** A controller writes a skill "Monthly board revenue pack": which definitions and tables to use, the layout, the checks. She tries it privately, then shares it with Finance. Colleagues pick it in the web chat with `/`, a scheduled agent drafts with it, and Claude Code users get it at session start.

## What you can do {#can-do}

**Find what you may use** · Available — The **Library** lists skills, plugins, agent templates and connections next to your data. You see only what your groups were granted. Some instances also show skills and plugins on a separate **Marketplace** page.

**Add it to your stack** · Available — **Add to my agents** puts an item in your *stack*, the set of things your agents use. Remove it the same way. Plugins your admin marks as required are always in your stack.

**Use it everywhere** · Available — In the web chat, type `/` to pick a skill (the web chat itself is turned on by your admin). Claude Code receives your stack when a session starts; Codex and other folders get it with `agnes global enable`. Your own agents use only what you enable under their **Capabilities**. AI tools connected through the Agnes MCP connector can list your skills with their full text.

**Write your own in the Builder** · Available — Describe the procedure or attach a file; the Builder drafts it for you to edit. Then choose who can use it: **Only me**, **These groups** or **Everyone in the organization**. A plugin or a skill with supporting files is uploaded as a zip.

**Share in the Store** · Available — The *Store* is where people share what they built and others install, rate and vote on it. Older pages still say Flea Market. If an upload does not pass review you are told why. After an update, colleagues keep the previous approved version until the new one passes.

**Get curated plugins** · Available — Admins register git repositories of plugins maintained by a team. Agnes syncs them nightly and shows each plugin only to the groups granted it.

**Use tools from other systems** · Available — An admin connects other systems as *MCP sources* (MCP is the standard way AI tools call outside services). A tool marked **Writes not allowed** changes data and stays unavailable until an admin allows writes for one of your groups. Some connections need your own sign-in at **My connections** first.

## How it looks {#looks}

```screenshot
path: /library
state: Capabilities view filtered to skills and plugins, one row "Required", one row not yet added, the Filter menu open on "Not added yet"
crop: content area only, without the rail
caption: One list of everything you may use, with Add to my agents on each row.
```

```screenshot
path: /skills
state: the Builder with a drafted skill and the "Only me / These groups / Everyone in the organization" choice, "These groups" selected with two group chips
crop: full builder area
caption: The Builder drafts a skill from a conversation; you choose who gets it.
```

```screenshot
path: /chat
state: the message box with "/" typed and the menu listing built-in and stack skills (instance with chat on)
crop: message box and the open menu
caption: Type / to pick a skill in the web chat.
```

**Walkthrough.** In the Builder, describe the procedure and save it as **Only me**. Try it in a few chats with `/`. Then share it with your team's groups, who can add it at once while the review runs, or choose **Everyone in the organization**: it appears in the Library after the review passes.

## Who controls it {#controls}

**Requires:** an AI provider key for the automated model review; without one, items for everyone wait for an admin.

- **You** see items granted to one of your groups and decide what is in your stack, except required items.
- **An agent** uses only the skills and plugins enabled under its Capabilities, within its owner's access.
- **Authors** choose who can use what they built and can update it.
- **Admins** register curated marketplaces and MCP sources, grant plugins to groups as required or available, allow write tools, and work the Store review queue: retry a held review or override a block (recorded in the audit log).
- **The Store review** depends on who an item is for:
  - Every upload first passes instant checks: a valid package and enough content, and a scan for code execution, hard-coded secrets, destructive file operations and suspicious network access. A failing upload is refused with the reasons.
  - **Only me:** no further review while it stays private.
  - **These groups:** the groups can use it immediately; the model review starts at the same time, and if it rejects the item, they lose access.
  - **Everyone in the organization:** hidden until the model review passes, or until an admin approves it when no AI provider is set up.
  - If an admin turns the review off, uploads that pass the instant checks are published without the model review.

---

*Below: for builders*

## How it works {#how}

```diagram
title: How skills and plugins enter Agnes
kind: layers
nodes: Curated git repositories; Store uploads; Built-in plugins; MCP sources; Store review; Agnes catalog
edges: Curated git repositories -> Agnes catalog: nightly sync; Store uploads -> Store review: checks, then model review; Store review -> Agnes catalog: approved or group-shared; Built-in plugins -> Agnes catalog: shipped with Agnes; MCP sources -> Agnes catalog: tools, granted per group
caption: Every source lands in one catalog. Store uploads get instant checks first and a model review after.
```

```diagram
title: How they reach people
kind: layers
nodes: Agnes catalog; Grants and your stack; Library page; Web chat sandbox; Claude Code (marketplace.zip / marketplace.git); Your agents; MCP clients
edges: Agnes catalog -> Grants and your stack: filter per person; Grants and your stack -> Library page: browse, add, remove; Grants and your stack -> Web chat sandbox: installed at session start; Grants and your stack -> Claude Code (marketplace.zip / marketplace.git): one personal marketplace; Grants and your stack -> Your agents: Capabilities; Grants and your stack -> MCP clients: skills tool
caption: Each person receives only what is granted and in their stack.
```

**Sources.** Curated git repositories an admin registers (cloned nightly, read from `.claude-plugin/marketplace.json`), the Store, and the built-in plugins (`agnes-analyst`, `agnes-operator`, `artifact-publisher`, `data-app-builder`, and `agent-wallet` where the Agent Wallet is on).

**One marketplace per person.** Agnes re-serves the catalog filtered by the person's group grants and narrowed to their stack: required grants always, available grants once added. A plugin an admin disabled is removed before any grant is considered. Admins are not shown everything; they curate their own view by granting to a group they belong to. Claude Code fetches it with the person's token as `GET /marketplace.zip` (refreshed by a session-start hook) or by cloning `/marketplace.git`. After a mid-session change, `/update-agnes-plugins` then `/reload-plugins` refreshes Claude Code. The web chat installs the same skills into the chat sandbox at session start.

**One Library model.** The `/library` page, `/api/library`, `agnes library` and the `library_*` MCP tools read the same model, so name, owner, sharing and access state never differ between surfaces.

**Store review states.** Inline checks run synchronously on every upload; a failure is `422` with `"code": "validation_failed"` (manifest, content, quality) or a static-security block, and nothing is stored. After that, with `guardrails` on (default):
- `access=everyone`: the item is `pending` and the submission `pending_llm`; the model review runs in the background and either approves or blocks it. With no AI provider configured the submission stays at `pending_llm` until an admin retries or overrides.
- `access=private`: the submission is parked as unpublished and no model review runs. **These groups** is a private item plus group grants (`PUT /api/sharing/store_entity/{id}`); the grant releases the deferred review, grantees can install while it runs, and a rejection cuts their access on the next read.
- `private` to `everyone` re-enters review and lands on `pending`; `everyone` to `private` is a plain visibility change.
With `guardrails` off, inline checks still run and uploads are approved without the model review.

**Connections** come from MCP sources. In *passthrough* mode a source's tools are offered live to callers who were granted them; a tool that changes data needs an explicit write permission. In *materialize* mode results are stored as tables. A source can use one shared credential or each person's own.

## Build on it {#build}

### Complete example: publish a skill from one Markdown file

**Prerequisites:** the Agnes CLI signed in (`agnes auth login --server https://<your-agnes>`) and a `SKILL.md` with a description that says when to use it.

```bash
agnes store publish-md board-revenue-pack ./SKILL.md --type skill
agnes store status <id> --wait
```

**Expected result:** the first command prints `Published: id=<id> name=board-revenue-pack version=...` and, on an instance with review on, `Held for automated review`. `agnes store status --wait` polls until a verdict and exits `0` when the item is live (`approved` or `overridden`).

**Typical errors:**
- `422 validation_failed`: the instant checks failed, for example content that is too short. Nothing was stored; fix the file and run the command again. `GET /api/store/guardrails` returns the minimum content limits.
- Exit code `1` with `submission: blocked_llm`: the model review rejected it; the `summary` line says why.
- Exit code `2` after the timeout with `pending_llm`: no AI provider is configured, or the review is still running. An admin can retry or override it at `/admin/store/submissions`.

`publish-md` publishes to everyone. To keep an item private or share it with groups, use the Builder or `agnes store update <id> --access private`.

### Reference

**REST:** `GET /api/library`, `GET /api/library/{kind}/{item_id}`, `POST` / `DELETE /api/library/{kind}/{item_id}/membership` (add to or remove from your stack), `GET` / `POST /api/store/entities`, `GET /api/store/entities/{id}/status`, `GET /marketplace.zip`.

**CLI:**

```bash
agnes library list --filter kind=skill
agnes library show plugin <marketplace>/<plugin>
agnes library add skill <id>
agnes marketplace search -q "pdf" --source curated
agnes store upload skill ./my-skill.zip
agnes global enable --client codex
```

For admins: `agnes admin marketplace list|sync|disable-plugin|enable-plugin`, `agnes admin mcp source add|list|grant`, `agnes admin mcp tool grant`.

**MCP tools:** `library_list`, `library_show`, `library_add`, `library_remove`, `marketplace_search`, `marketplace_detail`, `skills`, `chat_skills`, `store_publish_markdown`, `store_status`, `store_rate`.

## Extend it {#extend}

- **Run a curated marketplace.** Any git host works. Add `.claude-plugin/marketplace-metadata.json` for covers, demo videos, documentation links and deprecation notes; `agnes marketplace scaffold-metadata <repo-path>` generates it and `--check` keeps it in sync in CI. A plugin the maintainers mark deprecated is retired on every instance that uses the repository.
- **Write skills agents pick correctly.** One purpose per skill, a description that says when to use it, a lean body with references beside `SKILL.md`. A skill linter flags uploads that are too long or near-duplicates, with a rule ID and a suggested fix.
- **Add an outside system.** Register any MCP server as a source (stdio, SSE or HTTP), or pick one from the built-in MCP catalog. An agent can hold its own credential for a source so scheduled runs act under the agent's identity.
- **Add a review rule.** The instant checks are a list of rules in the codebase; a new rule plus a test fixture extends them for every instance.
- **Ship a content system.** A content system is a skill that describes how a kind of document is written, used when publishing Artifacts; publish it from one `content-system.json` with `agnes content-system publish`. See [Publish and collaborate](p06-artifacts).

## What's next {#next}

Designed, not available yet:

- **Publish to everyone first, review after.** A proposal lets an item for everyone go live at once and has the review withdraw it afterwards if it finds a problem, with author notifications and an admin restore. Sharing with chosen groups already works this way. Status: proposed for approval (`docs/superpowers/specs/2026-07-28-skill-sharing-audience-model.md`, phase 2).

## Learn more {#more}

- User docs: *Skills and plugins* (`/documentation/skills-and-plugins`), *Connecting your AI tools* (`/documentation/connect-your-tools`), *The Agnes CLI and Claude Code* (`/documentation/cli-and-claude-code`), *Using Agnes from Codex* (`/documentation/using-agnes-from-codex`). Worked examples of passing and failing submissions: **Submission examples** (`/store/examples`).
- Related pages: [Chat with Agnes](p01-ask-agnes), [Agents that work for you](p05-agents), [Publish and collaborate](p06-artifacts), [Connect your own tools](p09-your-tools), [Governance, privacy and cost](p10-governance), [Technical deep dive](t-technical-deep-dive).

<!-- sources: docs/product/product-pages/REVISION-1.md; docs/product/product-pages/research/astra-review-1.md; GLOSSARY.md:218 (Store, Avoid: Flea Market); app/web/templates/marketplace_item_detail.html:608 and web/src/features/marketplace-guide/guides.tsx (Flea Market still shown); app/user_docs/skills-and-plugins.md; app/web/templates/skills.html:2926-2985,4245-4262 (Only me / These groups / Everyone in the organization, group share via PUT /api/sharing/store_entity); app/api/store.py:437-490 (422 validation_failed), 617-700 (release_deferred_review), 720-800 (access tier change), 3531-3620 (inline checks, guardrails/provider matrix, private deferral), 5230-5262 (grantee install rule), 4930 (_entity_review_blocked); app/api/sharing.py:1184-1200; CHANGELOG.md:8943 (private Store item shared with your group); cli/commands/store.py (publish-md, status exit codes, update --access); app/switches.py (guardrails); app/library_model.py; app/api/library.py; app/marketplace_server/router.py; app/api/mcp/foundation_tools.py; cli/commands/library.py, marketplace.py, admin_marketplace.py, admin_mcp.py; src/_builtin_marketplace/plugins/; docs/marketplace.md; docs/STORE_GUARDRAILS.md; docs/superpowers/specs/2026-07-28-skill-sharing-audience-model.md -->
