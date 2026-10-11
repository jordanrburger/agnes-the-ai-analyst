---
title: Knowledge and memory
summary: How {{ brand }} keeps your organization's shared knowledge, what the agent is given, how knowledge gets added, and how to keep a session out of it.
section: Working with data
order: 30
---

Data tells you *what* happened. Knowledge tells you how to read it: "revenue from the partner channel is booked a month late", "ignore accounts flagged as internal", "the EU region was split in two in 2025". {{ brand }} keeps this organizational knowledge in **corporate memory** and gives it to your agent, so you don't have to repeat it in every conversation.

## Where knowledge lives

Knowledge in {{ brand }} comes in several forms, and your agent can draw on all of them:

| Kind | What it is | Where to see it |
|---|---|---|
| **Memory domains** | Short, reviewed memory items grouped by topic, such as rules, caveats and known pitfalls. | [Memory](/memory) |
| **Definitions** | Agreed metrics and glossary terms. | [Definitions](/semantic-layer), see [Metrics, definitions and the glossary](/documentation/metrics-and-definitions) |
| **Files and documents** | Documents you or your organization have uploaded, which the agent can search. | [Library](/library), under **Knowledge** |
| **Table descriptions** | Notes, gotchas and example questions attached to data packages and tables. | The package and table pages, see [Finding and adding data](/documentation/finding-data) |

Like everything else, you only see memory domains that are granted to one of your groups.

Corporate memory is off unless your admin has turned it on. While it is off, no memory items reach your agent, and memory domains stay empty.

## Browsing a memory domain

Open [Memory](/memory) and choose a domain. The domain page lists the memory items in that domain that reach you (an admin sees all of them), each with its title, its text and its revision number. It also has an **Ask {{ brand }}** button that opens a chat about the domain.

## What the agent is given

When corporate memory is on, a memory item reaches you when both of these are true:

- it is shared with everyone, or with one of your groups;
- it sits in a memory domain granted to you.

When a conversation starts, your agent is given the items that reach you, up to a fixed size. Items backed by the most people come first. When a question calls for more, the agent searches your documents, the knowledge base, the definitions and the data catalog in one go, and that search finds every item that reaches you. You can prompt it: *"Check our knowledge base for anything about how refunds are recorded."*

A plain chat doesn't carry personal notes from one conversation to the next. If a rule should always apply, it belongs in shared knowledge or in the definitions, not in a chat you hope the agent remembers.

If your instance has [agents](/documentation/agents) turned on, each agent you build can also keep its own private memory notebook. As the owner, you choose whether the agent may write to it and review what it has saved, from [Agents](/agents).

## How knowledge gets added

Memory items come from your conversations, in two ways. Session analysis notes the moments where someone teaches or corrects the agent ("no, cancelled orders shouldn't count") or explains a business rule unprompted, and you can suggest a fact yourself while you chat, as described below. Each becomes a proposal that records where it came from.

A proposal becomes a memory item only after an admin, or a curator of its memory domain, reviews and approves it. They can edit the wording, the domains and who it is shared with before they approve, and they can retire an item that is no longer true. Review happens from the command line or the API; there is no review page in the web app yet.

To get a fact into corporate memory, state it in a chat conversation. That is how admins add knowledge too.

If you want a fact shared, you can suggest it yourself while you chat: when the line under an answer reads **Remember for everyone**, press **Suggest for everyone**. The fact goes to your organization's reviewers as a proposal, usually within minutes, and nobody receives it until a reviewer approves it. See [What the chat remembers about you](/documentation/chat-memory).

Memory items are checked again over time. Each item's checks are re-run every couple of weeks, and sooner after a reviewer reworded it or a note supporting it was withdrawn. When an item's check stops passing, or nobody has used an item for a long time, reviewers receive a proposal to update or retire it. Nothing changes until a reviewer decides.

If your organization also uses Kai with the same Keboola project, the notes a Kai admin approved arrive in {{ brand }} as proposals for review. Nobody receives one until a reviewer approves it, unless an administrator has chosen to trust notes Kai already approved, which takes effect only once {{ brand }} can check them. If a note is deleted or edited in Kai, {{ brand }} proposes retiring the knowledge it supported, or reverting it to its earlier wording, and only when nothing else supports it. A reviewer decides.

## Keeping a session out of it

For what happens to your conversations and how to keep a session out of shared knowledge, see [Privacy and your data](/documentation/privacy-and-your-data).

## Best practices for good knowledge

The same habits make a correction in a chat turn into useful knowledge:

- **One fact per item.** "Partner revenue lags by one month" is easy to find, check and retire. A paragraph covering five rules is not.
- **Be specific and testable.** Name the table, column, segment or date. Don't write "the data is weird around the migration". Write "orders before 2025-03-01 in `orders` have no `region`. Use `legacy_region` instead."
- **Say why.** "Exclude internal accounts (`is_internal = true`), because they are test data" helps the agent handle cases the rule doesn't cover.
- **Correct the agent clearly.** When an answer is wrong because of a business rule, state the rule in a full sentence. That is what a proposal is made from.
- **Keep secrets and personal details out.** Never put passwords, tokens, or customer names and contact details into a correction or a note meant for shared knowledge.
- **Put metric definitions in the right place.** A formula such as "how we calculate churn" belongs in the definitions, not in memory. See [Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## For CLI and Claude Code users

If you work with the {{ brand }} CLI (see [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)):

- `agnes pull` writes your memory domains into your workspace, one file per domain, holding the items that reach you. A domain granted to your group as **Automatic** is always written; for any other domain, choose to keep a local copy on the domain's page. Claude Code loads these files automatically at the start of every session. Run `agnes pull` again to refresh them. While corporate memory is off, the files are written with no items in them.
- Your workspace's `.claude/CLAUDE.local.md` holds your personal notes. It is uploaded to the server when you run `agnes push`. Don't keep anything there that you wouldn't want an admin to read.
- `agnes search "<words>"` searches documents, knowledge, metrics, glossary terms and tables in one go.
- Type `/agnes-private` in a Claude Code session to keep that session's transcript from being uploaded. It also removes any copy of that session that was already uploaded.

### For admins and curators

- `agnes admin memory proposals list`, `show`, `approve` and `reject` review proposals.
- `agnes admin memory items list`, `show` and `retire` look after the items that are already in memory.
- `agnes admin memory-domain list`, `create`, `edit` and `delete` manage memory domains. In the web app, the same is on [Corporate memory](/admin/corporate-memory), which also shares a domain with groups and restores a deleted one.
