---
title: Knowledge and memory
summary: How {{ brand }} keeps your organization's shared knowledge, what the agent is given, how knowledge gets added, and how to control whether your sessions contribute.
section: Working with data
order: 30
---

Data tells you *what* happened. Knowledge tells you how to read it: "revenue from the partner channel is booked a month late", "ignore accounts flagged as internal", "the EU region was split in two in 2025". {{ brand }} keeps this organizational knowledge in **corporate memory** and gives it to your agent, so you don't have to repeat it in every conversation.

## Where knowledge lives

Knowledge in {{ brand }} comes in several forms, and your agent can draw on all of them:

| Kind | What it is | Where to see it |
|---|---|---|
| **Memory domains** | Short, curated knowledge items grouped by topic, such as rules, caveats and known pitfalls. | [Memory](/memory) |
| **Definitions** | Agreed metrics and glossary terms. | [Definitions](/semantic-layer), see [Metrics, definitions and the glossary](/documentation/metrics-and-definitions) |
| **Files and documents** | Documents you or your organization have uploaded, which the agent can search. | [Library](/library), under **Knowledge** |
| **Table descriptions** | Notes, gotchas and example questions attached to data packages and tables. | The package and table pages, see [Finding and adding data](/documentation/finding-data) |

Like everything else, you only see memory domains that are granted to one of your groups.

## Browsing a memory domain

Open [Memory](/memory) and choose a domain. The domain page has an **Ask {{ brand }}** button that opens a chat about the domain. Each item shows its title and text, plus some of these labels:

- **Required**: required reading. Your agent always gets this item, and you can't dismiss it.
- A category, a source, and a **status** when the item isn't approved yet.
- A confidence score, when the item was picked up automatically.
- Tags and the people who contributed it.

Each item has these actions:

- **Upvote** (useful) or **downvote** (outdated). Votes feed the admin's review queue and decide the order items appear in for everyone. On many instances, upvoting an approved item also adds it to what your own agent is given.
- **Dismiss** takes an item that isn't required out of what your agent is given. **Undismiss** brings it back.

## What the agent is given

When a conversation starts, your agent receives the knowledge you have access to:

- **Required items** from your memory domains, always.
- **Other approved items**, according to how your admin has set up memory. On many instances, these are the items you've upvoted.
- **Everything else it can search.** When a question calls for it, the agent searches your documents, the knowledge base, the definitions and the data catalog in one go. You can prompt it: *"Check our knowledge base for anything about how refunds are recorded."*

On an instance where your admin has turned on the new corporate memory, delivery is simpler: every approved item meant for you reaches your agent, with no vote and no **Required** flag. An item is meant for you when it is shared with everyone or with one of your groups, and sits in a memory domain granted to you. The items most people have backed are given to the agent when the conversation starts; the rest it finds by searching the knowledge base. Votes and dismissals don't change what the new corporate memory delivers.

A plain chat doesn't carry personal notes from one conversation to the next. If a rule should always apply, it belongs in shared knowledge or in the definitions, not in a chat you hope the agent remembers.

If your instance has [agents](/documentation/agents) turned on, each agent you build can also keep its own private memory notebook. As the owner, you choose whether the agent may write to it and review what it has saved, from [Agents](/agents).

## How knowledge gets added

There are several ways knowledge enters corporate memory. Which ones are active depends on how your admin has configured your instance.

- **Admins add and curate items directly.** They can also mark an item **Required** so every agent in scope gets it.
- **From your conversations.** When you correct the agent ("no, cancelled orders shouldn't count") or explain a business rule unprompted, {{ brand }} can pick it up as a *candidate* knowledge item. The candidate is tagged with where it came from.
- **From your personal notes**, if you use the CLI. See below.
- **Memory mining**, if you opt in. See the next section.

On an instance where your admin has turned on the new corporate memory, the last three don't run. Instead, session analysis notes the moments in your conversations where you teach or correct the agent, and your admin can see them.

If you want a fact shared, you can suggest it yourself while you chat: when the line under an answer reads **Remember for everyone**, press **Suggest for everyone**. The fact goes to your organization's reviewers as a proposal, usually within minutes, and nobody receives it until a reviewer approves it. See [What the chat remembers about you](/documentation/chat-memory).

By default, an automatically detected item doesn't reach other people's agents until an admin approves it. Your admin can choose a different policy for your instance. Admins also merge duplicates and resolve contradictions between items. If you add an item that is almost word for word an existing one but negates it or changes a number, it is kept as its own item and flagged as a possible contradiction for an admin to review, instead of being merged into the original.

## Memory mining and your consent

Open [Memory mining](/me/memory-mining) to opt in or out of **memory mining**. If you opt in, an admin can distill reusable knowledge from your past session transcripts into shared corporate memory that other people can see. Each item is scanned for personal data, records that it came from you, and is reviewed by an admin before it goes live.

Memory mining is **off until you opt in**, and you can change your choice at any time. The status on the page shows your current setting.

This setting covers memory mining only. It does not stop the automatic pickup of corrections and definitions from your conversations described above. For what else happens to your conversations and how to keep a session out of it, see [Privacy and your data](/documentation/privacy-and-your-data).

## Best practices for good knowledge

Whether you're correcting the agent in a chat or proposing an item to your admin, the same habits make knowledge useful:

- **One fact per item.** "Partner revenue lags by one month" is easy to find, check and retire. A paragraph covering five rules is not.
- **Be specific and testable.** Name the table, column, segment or date. Don't write "the data is weird around the migration". Write "orders before 2025-03-01 in `orders` have no `region`. Use `legacy_region` instead."
- **Say why.** "Exclude internal accounts (`is_internal = true`), because they are test data" helps the agent handle cases the rule doesn't cover.
- **Correct the agent clearly.** When an answer is wrong because of a business rule, state the rule in a full sentence. That is what a candidate is made from.
- **Keep secrets and personal details out.** Never put passwords, tokens, or customer names and contact details into a correction or a note meant for shared knowledge.
- **Vote.** Upvote items that helped you and downvote ones that are out of date. It's the cheapest way to keep memory accurate.
- **Put metric definitions in the right place.** A formula such as "how we calculate churn" belongs in the definitions, not in memory. See [Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## For CLI and Claude Code users

If you work with the {{ brand }} CLI (see [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)):

- `agnes pull` writes the memory you have access to into your workspace. Claude Code loads it automatically at the start of every session. Run `agnes pull` again to refresh it.
- Your workspace's `.claude/CLAUDE.local.md` holds your personal notes. It is uploaded to the server when you run `agnes push`, and your instance may use it as a source of candidate knowledge. Don't keep anything there that you wouldn't want an admin to review.
- `agnes search "<words>"` searches documents, knowledge, metrics, glossary terms and tables in one go.
- Type `/agnes-private` in a Claude Code session to keep that session's transcript from being uploaded. It also removes any copy of that session that was already uploaded.
