---
title: Skills and plugins
summary: Find, add and build the skills, plugins and agent templates that teach {{ brand }} how your team works.
section: Building with {{ brand }}
order: 20
---

## What they are

| Kind | What it is | Example |
|---|---|---|
| **Skill** | A step-by-step recipe an agent loads when it is relevant — how to run a report, how to shape a query, how your team does a thing. | "Monthly board revenue pack" |
| **Plugin** | One install that brings several things at once: skills, agent templates, and sometimes commands or tool connections. | "Finance toolkit" |
| **Agent template** | A ready-made role and set of instructions for an [agent](/documentation/agents). It carries no data access of its own. | "Support ticket triager" |

Skills are how you stop repeating yourself. Instead of explaining the same
procedure in every chat, you write it down once and the agent follows it
whenever the task comes up.

Items come from two places: ones your organization curates and publishes,
and community items that other people here have shared. What you can see is
decided by your groups, so a colleague may see a different list.

## Finding and adding them

Open [Plugins](/plugins). It has three tabs: **Skills**, **Plugins** (bundles
of skills) and **Connections** to your other tools. Each row says what it
does and has one button: **Add** puts a skill or plugin in your stack, and
**Added** takes it out again; the row stays where it is either way. Items your
admin requires say **Always on**. A mark after the name says where it comes
from: **Organization** (published by your organization), **Verified** (checked by
your organization), **You**, or the person who shared it. Organization and Verified
ones are listed first. An item's page shows the same mark beside its name. Data,
files and memory stay in the [Library](/library). (Some instances call this page
Marketplace in the navigation; it is the same page, at [/marketplace](/marketplace).)

- Search by name or topic, or filter by kind.
- Open **Filter** and choose **Agents use it**: **Not added** shows what you
  could add, **Added** and **Always on** what you already use.
- Open **Filter** and choose **Trust**: **Verified** shows what your organization
  published or checked, **Community** what colleagues shared. **Marketplace**
  filters by where an item comes from; colleagues' items are under **Flea Market**.
- Open a row to read what it does, its use cases and what it contains. A
  plugin's panel lists the skills it includes, each with what it does.
- Use the row's **Add** button to put it in your stack. Removing
  it works the same way.

Some plugins are marked required by your admins. Those are always in your
stack and cannot be removed. When your admins have switched on *Plugins
granted to Everyone reach agents*, a plugin granted to Everyone is always on
too, whatever its tier.

If you expected to find something and it is not listed, you may not have
been granted access — ask your admin rather than assuming it does not exist.

Admins can open every plugin, but a plugin reaches your agents only when it is
granted to one of your groups. Adding one that no group of yours holds is
refused with "grant it to one of your groups first". A plugin you added before
its grant went away is listed under **Subscribed, not delivered**, with the
reason, by `agnes my-stack show` and `agnes refresh-marketplace`.

## Where they apply

Once something is in your stack, it follows you:

- **Web chat.** The chat agent uses a skill when a question calls for it.
  Type `/` in the chat composer to see the skills and commands your chat
  has — the built-in ones plus, where your instance delivers them to chat,
  the ones in your stack — and pick one directly.
  A plugin arrives there whole: a helper script or command-line tool it
  ships beside its skills is available to the chat agent too. On an instance
  whose chat runs on the Copilot engine, a plugin brings its skills, its
  commands, its agents (the chat agent can hand a piece of work to one, in
  your own private chat as well), its
  MCP servers (each call to one of those servers' tools asks for your approval
  first) and the hooks that run before or after a tool call, when you send a
  message and when the chat session starts (`PreToolUse`, `PostToolUse`,
  `PostToolUseFailure`, `UserPromptSubmit`, `SessionStart`). Pick a command in
  the `/` menu, type its arguments after it, and it runs as it does elsewhere.
  A hook can stop a tool call or add context, but it cannot approve one: a call
  that needs your approval still shows the approval card. Its hooks for other
  events are not loaded there.
  A plugin you add or remove during a chat applies in a new conversation.
- **Claude Code.** If you use {{ brand }} in Claude Code (see
  [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)),
  your stack is delivered there as a plugin marketplace and kept up to date
  when a session starts. After adding or removing something mid-session, run
  `/update-agnes-plugins` in Claude Code, then `/reload-plugins`, to apply
  it without restarting.
- **Your agents.** An agent uses only the plugins and skills you enable under
  **Capabilities** at [Agents](/agents).

## Use a skill in an external assistant

Open the skill in [Plugins](/plugins) and check **Skills over MCP**. A compatible assistant can discover a skill after you add it to your stack (or your organization makes it required) and an admin approves the version for external use. Follow the [connection guide](/connect) to check which setup your client supports.

To approve a version, open the skill as an admin, check its instructions and reference files, then copy its approval key. In [Instance settings](/admin/server-config/integrations), add the key to **MCP access → Approved skill versions**. A key covers one edition of all the files. When the current package changes, it disappears from the MCP catalog until an admin approves the new version or restores the approved package. Remove a key to stop serving that edition. Turning off **Skills over MCP** stops serving the whole catalog.

The native catalog currently accepts a `SKILL.md` and UTF-8 Markdown reference files. Use the Agent Skills format with a name matching the skill directory. Keep private documents and credentials in the systems that already control access to them. Reference these systems through tools in the skill's instructions. An assistant can retain previously downloaded instructions. {{ brand }} checks access on every tool call, including after an approval is withdrawn.

### Try it with documents synced from SharePoint

Create a skill in the Builder with this description and a read-only procedure. Publish it through your usual review and distribution workflow. Test with a collection and document the pilot user can read.

```markdown
---
name: company-documents
description: Find internal policies, approvals, and decisions in documents synced to {{ brand }}, including SharePoint. Cite the passage that supports the answer.
---
Start in {{ brand }} with `collections_list` to identify the relevant collection.
Use `collections_search` with distinctive terms. Open a relevant hit with
`collection_file_read`, using its returned `read.arguments`. Answer from the
passage and link to the document. Say what you checked if you cannot find
the answer. Use this workflow for reading synchronized documents.
```

## Connections to other systems

[Plugins](/plugins) also lists the **connections** your agents can use:
other systems your admins have linked to {{ brand }}, such as a ticket
tracker or a document store. Each connection brings a set of tools, and
opening its row shows them and marks the ones that can change data in that
system. A tool marked **Writes not allowed** is one your agents cannot call
until an admin allows writes for one of your groups.

If you are an admin, you can call every connection's tools yourself, in your
own chats too, but the agents you create cannot: an agent gets only the tools,
and the permission to change data, granted to its owner's groups, in web chat,
Slack, scheduled runs and the agent API alike. When an instance has **Show which
connection tools agents get** turned on, a tool granted to none of your groups
is marked **Not granted to your groups** (or **Writes not allowed** when only
the permission to change data is missing), and the connection's row says how
many of its tools agents you create get. Grant the tool to one of your groups
in MCP sources to let them use it. With the same setting on, the agent is told
about the missing tool when a conversation starts, so it says so instead of
looking for it.

You do not add or remove connections yourself. An admin decides which ones
your groups get, so if one you expected is missing, ask your admin.

Some connections run on a sign-in shared by your whole workspace. Others run
on your own: the row says **Sign in needed** until you sign in, or
**Sign-in expired** once your sign-in lapses, and your agents cannot use that
connection until you sign in again. On the **Connections** tab these come
first, under **Needs your sign-in**, each with a **Sign in** or **Reconnect**
button; you can also sign in at
[Settings › Connections](/settings/connections).

## Building your own

Open the [Builder](/skills?type=skill) from [Plugins](/plugins): **Add**,
then **Build a skill**. To make a
plugin instead, switch the type from the menu next to the Builder's title.

1. **Describe it.** The builder has a conversation: tell it what the skill
   should do ("how to pull last quarter's revenue by region") or attach a
   file, and it drafts the content, a description and a name. Everything it
   drafts stays editable.
2. **Check it.** The builder runs an advisory check on the draft; what each
   finding means and how to fix it is in
   [Skill review findings](/documentation/skill-guidelines). A skill's
   body has a minimum length; shorter drafts are refused when you save.
   For a skill or an agent template, **Preview** runs a real conversation
   with the draft loaded. When it asks you a question or needs your
   permission for a tool, Preview shows a card to answer, skip, allow or
   deny, the same way [agent Preview](/documentation/agents) does.
3. **Choose who can use it:**
   - **Only me** — it lands on the Skills tab in Plugins, already added for
     you, so your chats can use it right away. Admins on this instance can
     still see it.
   - **These groups** — shared with the groups you pick.
   - **Everyone in the organization** — published to Plugins for
     everyone, after an automated review.
4. **Save.** Drafts are kept in your browser while you work. The name
   your item gets in the store has your username appended, and the builder
   shows it before you save.

For a plugin, the full name, including `-by-` and your username, must fit
within 64 characters. Uploads, previews and renames explain how many
characters are available for the name you choose. A plugin whose name is
already too long must be renamed before you upload a new version or set its
access to everyone with `agnes store update --access everyone`. If your username alone leaves no room for a plugin name, you
need an account with a shorter username.

Publishing widely goes through review: usually an automated check that takes
under a minute, and on some instances an admin's approval. Your skill is added
for you as soon as it is approved; if you take it out later, a new version does
not add it back. If the review
does not pass, you are told why — fix the draft and save again. Where your
admin has turned on the newer review, you are told which check stopped it:

- **Security check**: the review found a risk, and a second, stronger review
  agreed. Fix the findings and save again, or ask an admin to override.
- **Content-quality check**: a description is too vague. Rewrite it (the
  suggested rewrite is accepted next time) and save again.
- **Too large to review in full**: the review could not read the whole
  submission, so an admin reviews it. The size itself needs no fix; you get a
  notification when the admin decides, and smaller submissions avoid the wait.

Worked examples of good submissions are at
[Submission examples](/store/examples).

Changed your mind while an upload is still waiting for review? Open its page
in Plugins and choose **Delete** from the page's menu. That withdraws the
upload. Once a review has flagged the upload, Delete stays locked.

Already have a packaged plugin (a `.zip`)? Choose **Add > Upload a skill or
plugin** on the Skills tab, upload it at [/store/new](/store/new),
or attach it in the Builder's plugin flow.
Claude Code installs a plugin only when `agents` in its `plugin.json` lists
agent files (`"./agents/reviewer.md"`) and `hooks` names hooks files; a folder
there is refused, so the upload is too. List the files, or drop the key:
Claude Code reads `agents/` and `hooks/hooks.json` by default.

If `agnes update` reports that a plugin in your stack fails to install, it
prints the `agnes marketplace remove` command that takes it out of your stack.

A skill with supporting files — a `SKILL.md` and, say, a `reference/` folder
beside it — is also uploaded as a `.zip`, because the Builder's skill flow
takes one Markdown file. Zip the folder that holds `SKILL.md`, open
[/store/new](/store/new) and keep the type on **Skill**. The supporting files
ship with the skill, and it needs no `plugin.json` — that file belongs to
plugins only.

### Publishing a content system

A content system — a guide to how a kind of document is composed and
written, used when publishing [Artifacts](/artifacts) — is a skill with a
fixed shape: one `content-system.json` file describing the outline, method,
voice and checklist. {{ brand }} writes the skill's instructions from that
file for you, so you never edit them by hand, and the skill carries no other
files. Publish it from the command line:

```bash
agnes content-system publish --payload content-system.json            # for everyone, after review
agnes content-system publish --payload content-system.json --private  # only you
agnes content-system update <id> --payload content-system.json        # a new version
```

A content system keeps the name it was published with. It can be published
or changed only by you, not by an agent working inside a chat.

### Updating what you published

A skill, agent template or plugin you published can be updated in place:
the new version goes through the same review, and people keep getting the
previous approved version until the new one passes. The same holds for an
item you keep to yourself (**Only me**): a version the review blocks is never
used, you keep the last version that passed, and the next one that passes
replaces it. Passing the review does not publish an item you kept to yourself;
`agnes store update <id> --access everyone` does. Its type (skill, agent,
plugin) cannot change.

Plugins that your organization curates in a git repository are updated by
their maintainers and refreshed by {{ brand }} automatically.

### From the command line

```bash
agnes library list --filter kind=skill   # the skills in your Library
agnes library add skill <id>             # add one to your stack
agnes marketplace search -q "pdf"        # search curated and community items
agnes store publish-md my-skill ./SKILL.md --type skill   # publish from one Markdown file
agnes store upload skill ./my-skill.zip  # publish a skill folder with supporting files
agnes store status <id> --wait           # follow the review; a blocked one lists what to fix
agnes store mine                         # download a copy of what you have published
```

To back up Store items, use `agnes admin store pull --out backup.zip`.
An admin can restore the ZIP with `agnes admin store push backup.zip`.
A bundle can contain up to 10,000 ZIP members, including its manifest. Restore
also requires the ZIP to be at most 200 MiB both compressed and unpacked.
Use `--type`, `--category`, `--owner` or `--search` to back up smaller
selections as separate ZIPs.

## Writing a good skill

- **One purpose per skill.** A skill that solves one clear problem is easier
  to find and easier for an agent to pick correctly. If yours covers two
  unrelated jobs, split it.
- **The description says *when* to use it.** The agent decides whether to
  load a skill by reading its description. "Use when preparing the monthly
  board pack from finance data" works; "Finance helpers" does not. Aim for
  one or two sentences.
- **Say what it does for people.** A skill has two optional fields beside
  its description: **What it does**, one sentence about the outcome (up to
  120 characters), and **Try asking**, one example question someone could ask
  an agent. They are written for the people choosing a skill, not for the
  agent.
- **Keep the body lean.** Give the steps, the rules and one good example.
  Very long skills are flagged by the review; move background material into
  reference files beside `SKILL.md` and upload the folder as a `.zip` (see
  *Building your own* above).
- **Be concrete about your data.** Name the tables, metrics and definitions
  to use, and the ones to avoid. Point at the organization's metric
  definitions rather than restating formulas that may drift.
- **Say what "done" looks like.** The output format, the checks to run
  before answering, and when to stop and ask.
- **Check for an existing skill first.** Search Plugins before writing
  a new one. Improving an existing skill beats publishing a near-copy.
- **Try it before you publish.** Keep it private, use it in a few real
  chats, then share it with a group or everyone.
