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
| **Memory domains** | Short, reviewed memory items, such as rules, caveats and known pitfalls, grouped by who receives them: a domain is shared with the whole organization or with particular groups. | [Memory](/memory) |
| **Definitions** | Agreed metrics and glossary terms. | [Definitions](/semantic-layer), see [Metrics, definitions and the glossary](/documentation/metrics-and-definitions) |
| **Files and documents** | Documents you or your organization have uploaded, which the agent can search. | [Library](/library), under **Knowledge** |
| **Table descriptions** | Notes, gotchas and example questions attached to data packages and tables. | The package and table pages, see [Finding and adding data](/documentation/finding-data) |

Like everything else, you only see memory domains that are granted to one of your groups. An admin who pauses admin mode on their profile is treated the same way on the memory pages in that browser: they list only the memory the admin's groups grant, which is how to check what everyone else receives. The pause belongs to the browser, so `agnes pull` and other commands that sign in with a token still run as an admin.

Corporate memory is off unless your admin has turned it on. While it is off, no memory items reach your agent, and memory domains stay empty.

## The items you receive

[Items you receive](/memory/items) lists every memory item {{ brand }} uses when it answers you, with its text, its domains and why it reached you: how many conversations taught it, or that a reviewer added it. Search it, or filter it by domain.

## Browsing a memory domain

Open [Memory](/memory) and choose a domain: its details open beside the list, and **Open** there shows the domain page. The domain page lists the memory items in that domain that reach you, leaving out any you dismissed (an admin sees all of them, unless they paused admin mode on their profile), each with its title, its text and its revision number. It also has an **Ask {{ brand }}** button that opens a chat about the domain.

## What the agent is given

When corporate memory is on, a memory item reaches you when both of these are true:

- it is shared with everyone, or with one of your groups;
- it sits in a memory domain granted to you.

When a conversation starts, your agent is given the items that reach you, up to a fixed size. Items backed by the most people come first. When a question calls for more, the agent searches your documents, the knowledge base, the definitions and the data catalog in one go, and that search finds every item that reaches you. You can prompt it: *"Check our knowledge base for anything about how refunds are recorded."*

## Dismissing an item

If an item doesn't help you, dismiss it from [Items you receive](/memory/items). It then stops reaching you everywhere: your chats, the files `agnes pull` writes and your knowledge searches. It still reaches everyone else, because a dismissal is about what you receive, not about whether the item is true. In a chat you share with other people, or with an agent acting for several people, an item is left out only when every one of them dismissed it.

Dismissed items stay on the page under **Dismissed**. Restore one there, and it reaches you again straight away.

## Reporting a problem with an item

If an item is wrong or out of date, choose **Report a problem** on [Items you receive](/memory/items) and say what is wrong. Your report goes to a reviewer as a correction, the same way a correction in a chat does. The item stays as it is until a reviewer approves a change, so a report never edits it directly. You can send up to five reports a day.

A plain chat doesn't carry personal notes from one conversation to the next. If a rule should always apply, it belongs in shared knowledge or in the definitions, not in a chat you hope the agent remembers.

If your instance has [agents](/documentation/agents) turned on, each agent you build can also keep its own private memory notebook. As the owner, you choose whether the agent may write to it and review what it has saved, from [Agents](/agents).

## How knowledge gets added

Memory items come from your conversations, in three ways. Session analysis notes the moments where someone teaches or corrects the agent ("no, cancelled orders shouldn't count") or explains a business rule unprompted. You can suggest a fact yourself while you chat, as described below. And you can report a problem with an item you receive.

Each of these lessons goes to the improvement agent. For every lesson it looks at the memory items and open proposals closest to it, and decides: propose a new item, propose a change to an existing one, propose retiring one that is no longer true, flag two items that contradict each other, add the lesson as support for a proposal that is already open, or do nothing when the lesson adds nothing. It also picks the memory domain whose readers need the lesson, usually one: the domain shared with everyone for what a headline figure means or how it is counted, such as revenue or customers, or a team's domain for that team's own procedures, approval rules and internal measures, even when they mention figures the whole organization uses. A rule for when a new hire counts in headcount is the people team's own measure; what gross margin means goes to everyone. Each proposal records the conversations it came from, so a reviewer can see why it was made.

Some lessons are not something a person taught but a **source gap**: a documented table, column or definition turned out to be wrong or silent. A source gap never enters Review as a memory proposal. The improvement agent records every one on the [Source gaps](/admin/improvement/source-gaps) tab under **Found in conversations**, as one of two kinds:

- **Fix to make**: something someone must correct in the data or the documents, such as a deck that must be updated before it goes to a client. It is never promoted into memory. When it names a metric that has an owner, and metric governance is on, it goes to that owner, who sees it beside the metric and dismisses it once it is fixed; otherwise it waits for the admins.
- **Knowledge**: a rule a later answer must follow.

The tab says for each gap what kind it is and where it went (the metric owner, by name, or Admins). An admin can open a gap, read the conversations behind it (with super admin mode on, this needs Transcript access), dismiss it, or **Promote** a knowledge gap: into a memory proposal in Review, keeping its evidence and the rule it implies (only admins see and decide it, since its evidence may quote conversations about data a domain's curators cannot read), or into a semantic-layer proposal when a model covers the dataset. Review holds what people taught or corrected, the facts they suggested with **Suggest for everyone**, Kai notes, and semantic-layer edits (admin findings and promoted gaps). The Source gaps tab lists only the gaps found in conversations and links to the semantic-layer edits waiting in Review and those already applied.

A source gap is about data {{ brand }} already has. Data that is not in {{ brand }} at all is a **data request**, a separate queue. When the `cant_answer_reports` switch is on, an agent that cannot answer because the data is missing files a Can't-Answer Report, and reports that name the same missing thing join one request. Admins work them on the [Data requests](/admin/improvement/data-requests) tab: open one to read who asked and where the agent looked, then resolve it as **Added** (optionally naming the tables that now hold the data), **Duplicate** of another open request (its reports move there) or **Declined** with a note. A report that the agent cannot answer because nothing defines a term goes to the semantic layer's wrong-answer reports instead. From the command line: `agnes admin data-request list [words]` (the words narrow it), `show <id>` and `resolve <id> --as added|duplicate|declined`. The tab sits in the Improvement section of the admin menu, which is shown while Corporate Memory is on; with Corporate Memory off, the Inbox item and the Admin overview still open the tab.

A proposal becomes a memory item only after an admin, or a curator of its memory domain, reviews and approves it. Nothing is applied without review unless your organization has chosen to approve some proposals automatically. Reviewers can edit the wording, the domains and who it is shared with before they approve, and they can retire an item that is no longer true. Knowledge kept for a group never reaches more people without a person deciding it: automatic approval never widens an item, and only an admin may approve a change that does. When a proposal would widen an item, the approve dialog says so (**Widens: Sales → Everyone**), and a curator can approve it kept in its group with **Keep it in Sales**. Review happens on [Improvement](/admin/improvement), from the command line or the API. On the Waiting list, **Approve** and **Reject** sit on each row you may decide, and you can select several rows to approve or reject them together; the confirmation says how many proposals it covers and what changes in memory. A proposal whose checks failed or did not finish asks you to confirm (**Approve anyway**), and on a proposal you may not decide the row says who can instead: **Needs a Finance curator**, or **Needs an admin** when only admins may decide it, for instance because no one person curates every domain it names. When a waiting proposal's memory domain isn't shared with any group, one note above the list names those domains, with a **Share** button for each that opens Access (a curator is told to ask an admin instead), and the domain on each affected row reads **Not shared**. On a proposal's page, **Approve** and **Reject** sit side by side in the header, and the **Next step** note carries a button for what it recommends (**Re-run checks**, **Reject**, **Approve**, **Edit and approve**, **Edit statement**, or, for admins, sharing the domain on Access; a curator is told to ask an admin); a proposal you may not decide shows no decision buttons, and its **Next step** says who decides it. **Decided by** under Details names who may decide a waiting proposal: the curators of its domain, a curator of every domain it names, or an admin. After you approve or reject a proposal on its page, the next waiting proposal in the same search and filters opens, and the confirmation offers **View item** for the memory item an approval created; after the last one you are back on the Waiting list with your filters, which **← Review** also keeps. **Edit statement** rewrites a waiting proposal's statement and runs its checks again: the checks drafted for the old wording are dropped, checks a reviewer wrote are kept, and results from before the edit no longer count. It is not offered while the checks run or once the proposal is decided, and it stops with a message if someone else edited the statement first. Approving works the same way: if someone saved a new wording while you had **Approve** open, nothing is applied and the dialog shows their wording next to yours, keeping your note, so you choose which one to approve. Retiring an item lists the open proposals on it and says what happens to each: a proposal to retire it closes as approved, and a proposal that would change it stays in Review, where **Add as a new item** puts its statement back into memory as a new item. A proposal's page shows each piece of evidence with the person it came from and the kind of source (a chat, an analyst session, a Kai note or an item report), who decided the proposal, and its checks. The **Why** line, on the list and on the proposal's page, says what kind of evidence backs it and how many people and conversations it comes from, the same counts the **Evidence** section gives; evidence a reviewer added names the reviewer instead. Each check shows the question it asks, what a right answer says, the answers given with and without the change, and one sentence on whether the change made them right. When the checks didn't finish (the daily budget ran out, a run failed, or a reviewer decided while they ran), that sentence says so and why instead, and any answers already given are marked partial. A check judges what an answer means, not its exact words, so "don't name them" counts for "anonymous". Every proposal shows its check state beside its decision state: **Queued**, **Checking**, **Verified**, **No clear gain** (it gained, but by less than the required improvement an admin sets as **Required improvement** in [Instance settings](/admin/server-config)), **Failed** (a check got more answers wrong with it, even by one; the page names that check, marks it **Got worse** and opens it) or **Couldn't check**. The Checks section counts right answers without and with the change, such as "2 of 3 without it → 3 of 3 with it".

Before a reviewer decides, {{ brand }} checks a proposal by asking related questions with and without it. Checks cost model usage, so they share a daily budget an admin sets as **Memory check budget per day** in [Instance settings](/admin/server-config) under Knowledge & memory (in US dollars, per UTC day). A check never starts when it would cross the budget: it waits until the budget resets at midnight UTC. A proposal whose checks stopped on the budget says when they will run and its place in the queue; waiting proposals are checked oldest first, and a proposal whose checks have started three times without finishing is left for a reviewer to decide or re-run. You can always decide without the checks. A budget smaller than one check means no check can run at all, and Loop health says so. When today's budget is nearly or fully spent, the [Loop health](/admin/improvement/health) tab says so with a link to the setting, and the admin overview lists the proposals waiting on it under **Needs fixing**. A chat in the evidence opens from there when you may read it: the person who had the chat opens the chat itself, an admin opens the session transcript (every transcript view is audited; with super admin mode on, only an admin with Transcript access, who is also the only kind of admin to see the evidence quotes outside the domains they curate), and anyone else sees the source as a plain label. A memory item's page on the [Corporate memory](/admin/improvement/items) tab names who approved each revision and, under Usage, lists the conversations that received or found the item; each opens by the same rule.

One piece of knowledge waits in one proposal when your organization has turned on proposal merging. When a conversation adds something about the same task as a waiting proposal of the same domain and scope, such as a caveat to a recipe, {{ brand }} combines it into that proposal, with the evidence of both, instead of opening a second one; its checks then run again on the combined statement. When two proposals still say one thing, open one of them and choose **Merge into…** from its menu: pick the proposal to keep, edit the combined statement, and confirm. The kept proposal takes both sets of evidence and runs its checks again; the other is marked **Merged**, links to the kept one, and is never approved or delivered. Only proposals of the same domains and scope, making the same kind of change, can be merged, and a curator merges only within their domains.

A rejected lesson stays rejected. When a conversation teaches it again, even in other words, no new proposal is made: the conversation is added to the rejected proposal as evidence, so a reviewer can see that it came back. The lesson is proposed again only once two people who did not support it before teach it in conversations held after the rejection. A fact you suggest yourself with **Suggest for everyone** still reaches a reviewer. In both cases the new proposal says which proposal it reopens and repeats the reviewer's rejection note.

To get a fact into corporate memory, state it in a chat conversation. That is how admins add knowledge too.

If you want a fact shared, you can suggest it yourself while you chat: when the line under an answer reads **Remember for everyone**, press **Suggest for everyone**. The fact goes to your organization's reviewers as a proposal, usually within minutes, and nobody receives it until a reviewer approves it. See [What the chat remembers about you](/documentation/chat-memory).

Memory items are checked again over time. Each item's checks are re-run every couple of weeks, and sooner after a reviewer reworded it or a note supporting it was withdrawn. When an item's check stops passing, or nobody has used an item for a long time, reviewers receive a proposal to update or retire it. When {{ brand }} reads past conversations again with an improved reading, a lesson it no longer finds in a conversation stops counting as support for its proposal, and if that lesson was all that supported an item, reviewers receive a proposal to retire it. Nothing changes until a reviewer decides.

If your organization also uses Kai with the same Keboola project, the notes a Kai admin approved arrive in {{ brand }} as proposals for review. Nobody receives one until a reviewer approves it, unless an administrator has chosen to trust notes Kai already approved, which takes effect only once {{ brand }} can check them. If a note is deleted or edited in Kai, {{ brand }} proposes retiring the knowledge it supported, or reverting it to its earlier wording, and only when nothing else supports it. A reviewer decides.

## When a new statement contradicts memory

Sometimes a conversation says that an item in corporate memory is wrong: not that something changed, but that it was never true. The improvement agent then proposes resolving the contradiction with the newer statement.

- **When the newer statement comes from the knowledge's decision owner, it applies by itself.** A decision owner is a person with decision rights on the memory domain of every item the statement contradicts. It counts only as their own when they wrote it and confirmed it themselves: an answer they gave to an open question, a problem they reported on an item, or a note of their own they shared with the organisation. Something read out of a conversation, words another person wrote, a document the assistant quoted, or a reworded version of what they wrote is never enough. The items it contradicts must also reach the whole organisation, and the change must keep the item in the domains it is already in. The change still has to pass its checks, the same way any automatically approved proposal does, and only where your organization approves some proposals automatically. The proposal then records that decision owner as the person who decided it.
- **Otherwise a person decides.** The decision owner gets a decision request, also when their own statement failed its checks or could not apply automatically. The request shows both statements side by side, the newer one and what memory says now. When the items sit in no domain, in different domains, or in a domain nobody holds decision rights on, the admins get it instead. Knowledge kept for one group rather than the whole organisation gets no decision request, because a decision reaches everyone; it is decided in memory review. Choosing the newer statement changes memory; keeping what memory says now rejects the change. A reviewer can also decide the proposal on [Improvement](/admin/improvement/conflicts), and the decision request then closes by itself.

Until someone decides, the contradicted item is **disputed**. Agents still receive it, but marked as disputed, so an answer does not present it as settled. It shows as Disputed on [Items you receive](/memory/items), on a memory domain's page, in `agnes memory items list` and `agnes search`, and on the Corporate memory tab of [Improvement](/admin/improvement/items). It stops being disputed as soon as the contradiction is decided either way. See [Company decisions](/documentation/company-decisions) for how decision requests work.

## What you can't do

There are no votes on memory items and no items everyone is required to receive. An item reaches you because a reviewer approved it for everyone, or for a group you are in, in a domain you are granted, and it stops reaching you when you dismiss it or a reviewer retires it.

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
- {{ brand }} counts which memory items your Claude Code sessions used, so reviewers can see whether an item helps. `agnes pull` remembers which items it wrote, and `agnes push` sends that list with each session it uploads. A knowledge search inside a Claude Code session, through `agnes search` or the agent's `knowledge_search` tool, also records the items it found for that session. Only item ids are recorded, never your messages, and only items you can still receive count.
- `agnes memory items list` shows the memory items you receive. `agnes memory items dismiss <id>` and `restore <id>` change what reaches you, and `agnes memory items report <id> --note "<what is wrong>"` reports a problem to a reviewer.
- Type `/agnes-private` in a Claude Code session to keep that session's transcript from being uploaded. It also removes any copy of that session that was already uploaded, and erases its content from live session telemetry.

### For admins and curators

- `agnes admin memory proposals list`, `show`, `approve`, `reject`, `edit <id> --statement …` (rewrite a waiting proposal and re-check it) and `merge <keep> <other> --statement …` (merge two waiting proposals of one domain into the first) review proposals. `list --target source_gap` lists the source gaps, and `agnes admin memory proposals promote <id>` promotes one (`--to semantic_model --address … --op … --text …` for the semantic layer).
- `agnes admin memory items list`, `show` and `retire` look after the items that are already in memory. `list` shows the most recently updated items up to `--limit` and says when more match. The [Corporate memory](/admin/improvement/items) tab lists every item, the most recently updated first, with **Load more**; its search and filters look through all of them, not only the ones loaded.
- `agnes admin memory-domain list`, `create`, `edit`, `delete` and `restore` manage memory domains. An admin shares a domain with groups on [Access](/admin/access); a curator, who cannot open Access, asks an admin to do it, and the pages say so in place of the link. Until a domain is shared with a group, an item in it reaches only admins, which the [Corporate memory](/admin/improvement/items) tab says as "Reaches: Admins only". The **Reaches** column says who receives an item, worked out from its scope and its domains; the **Domain** column says what the item is about.
