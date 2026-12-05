---
title: Company decisions
summary: How {{ brand }} records the choices your organization has made, who may record one, and how a decision recorded in someone else's name waits for them to confirm it.
section: Working with data
order: 32
requires: company_decisions
---

A **company decision** is a choice your organization has made and every agent must follow, such as a policy, a definition or a standard: "economy class for flights under six hours", "revenue is counted when the invoice is paid". Each one records what was decided, why, who decided it and when, and which memory domain it governs.

A company decision is authority, not knowledge. Notes in [company memory](/documentation/corporate-memory), documents and conversations never change or outrank it. Only people record decisions; an agent never records one, and a memory note is never a decision.

## The Decisions page

The [Decisions](/decisions) page lists the decisions you can see; switch between the active decisions, the ones waiting for confirmation and all of them, or filter the list by typing. Open a decision to read its statement and rationale, who decided it, what it replaced and when it was recorded, confirmed, reaffirmed, rejected or retired. The actions you may take on it, such as confirm, reject, withdraw, reaffirm, retire and supersede, are on that page.

Record a new decision on [Record a decision](/decisions/new). When you are not an admin, choose the memory domain you hold decision rights on; only those domains are offered.

Only people with decision rights see the Record a decision link and the owner actions: reaffirm, retire and supersede show on a decision only when you hold decision rights on its memory domain.

## What agents see

Agents receive only **binding** decisions: the active ones in the memory domains you receive. A decision that is still waiting for confirmation, was rejected, was replaced or was retired binds nothing, and agents never see it. Neither does a decision whose memory domain was deleted: only its decision owners and admins still see it. This holds for every credential an agent uses, including the web chat and an AI connector working on your behalf.

## How agents receive decisions

Binding decisions reach an agent in two ways, and both show only the active decisions in the memory domains you receive.

**A rules file.** `agnes pull` writes the decisions to `.claude/rules/km_decisions.md` in your workspace, next to the company memory rules. Web chat sessions get the same file when a session starts. The file opens with a statement that the decisions are binding: agents follow them, cite the decision's id when they rely on one, and do not let memory notes or documents override them. If something contradicts a decision, the agent follows the decision and points out the conflict, and when a question needs a decision nobody has made, it says so instead of deciding. Do not edit the file; the next pull rewrites it.

**A size budget.** The file stays within a token budget, 4000 tokens by default, which an admin changes with `company_decisions.bundle_token_budget` on [Instance settings](/admin/server-config) (between 500 and 50000; it applies to the next pull or chat session, no restart). Decisions recorded in the last 30 days come first, then the ones agents have looked up most often, then the newest. Each full entry gives the title, the statement, who decided it and when, the memory domain (or "Organization-wide"), the id, and a mark when its review is overdue. The rationale is not included; an agent that needs it fetches the decision with `decision_get`. Decisions that no longer fit in full are listed by title and id under "More decisions: fetch with decision_get", and the file ends with a count of any decisions it could not list.

**Search.** Agents read decisions with the MCP tools `decisions_list` and `decision_get`. `knowledge_search` also returns the active decisions that match a question, marked as the `decision` result type and binding, and the global search and `agnes search` list them too. A decision found this way is no different from one in the file.

**Standing instructions.** An agent's instructions say that a company decision outranks memory notes and documents. The agent cites the id of each decision it relies on, follows the decision when a note, a document or a request contradicts it and says that they disagree, and says so when a question needs a decision nobody has made instead of deciding it itself. In web chat, a cited decision appears among the answer's sources with its title, and the citation counts as a lookup in the usage that orders the file.

Memory-check sessions get no rules files, so they do not receive the decisions file. When company decisions are switched off, or the instance does not use the Postgres app-state backend, no file is written and no decision is returned.

## Who may record a decision

To record, supersede, retire or reaffirm a decision you need **decision rights** on its memory domain: membership in a group that an admin has given decision rights on that domain on [Access](/admin/access). Admins have decision rights everywhere, and only admins record an organization-wide decision, one with no domain.

Owning a domain's company memory is not the same as deciding for it: a domain owner grant does not give decision rights. If `agnes decision record` says you lack decision rights for a domain, ask an admin to grant them or ask someone who has them to record the decision. For an organization-wide decision, ask an admin to record it.

Recording, confirming and every other change need your own sign-in or your own personal access token. A chat sandbox, an agent or a connector cannot do it for you.

## Recording a decision for someone else

When you record a decision and name another person as its decider, for example the head of a team who made the call in a meeting, the decision is **pending**:

- It is not binding until the named decider confirms it, and agents do not see it.
- The decider must hold decision rights on the domain themselves.
- They are told with a "Confirm a decision recorded in your name" notice in Needs you in their [Inbox](/inbox), on an instance that has one, and the decision is waiting on its own page.
- Only they can confirm it. Neither you nor an admin can confirm it for them.
- They can reject it with a note, and you can withdraw it while it is pending.

A pending decision can't be edited. To change its wording, withdraw it and record it again, so the decider always confirms exactly the text that will bind.

Only the recorder, the named decider, the domain's decision owners and admins see a pending or rejected decision.

## Changing a decision

What was decided never changes in place, so an agent that followed a decision always followed the same statement.

- **Supersede** records a new decision that replaces an old one. When you are its decider it takes effect at once and the old one reads as superseded; when it names someone else, the old decision stays in force until they confirm the new one. The new decision keeps the old one's memory domain unless you choose another. Moving a decision to another domain needs decision rights on both, and a decider you name other than yourself needs them on both too.
- **Retire** ends a decision without a replacement and needs a reason. A pending replacement of it is rejected.
- **Reaffirm** says a decision still holds. You choose its next review date as part of reaffirming it; leaving the date empty clears it. An active decision past its review date is marked overdue.
- **Edit** changes only the title, rationale or review date of an active decision.

Nothing is ever deleted: superseded, retired and rejected decisions stay in the log with who did what and when.

## Asking for a decision

When something needs a decision nobody has made, ask for one with a decision request on [Decision requests](/decisions/requests), linked from the Decisions page, with **Ask for a decision**. Give the question, what is at stake, and the competing answers if you know them. Choose the memory domain it belongs to when you can.

- **Who gets it.** The people with decision rights on the domain get an Inbox notice. When the domain has none, or the request has no domain, the admins get it and the request is marked as having no decision owner.
- **Asking again.** If an open request already asks the same question, ignoring case and spacing, your request adds your vote to it instead of opening another.
- **Agents.** An agent that hits an unsettled question can only draft a request. A draft reaches no one: only you see it, in your Inbox, until you confirm it. Confirming opens it, or adds your vote to an open request for the same question.
- **From a contradiction in the Brain.** When a new statement contradicts one the Brain holds and its author does not own that knowledge, {{ brand }} opens a request for the item's decision owners, or the admins when it has none. It asks one question, "Which is right about <subject>?", and the decide page shows the two statements side by side: **In the Brain now**, with who taught it, when it last changed and a link to its Brain page, and the new one, with who said it and when. You pick the one that is right and confirm, optionally saying why; that statement becomes the decision, titled with the subject, and you record it yourself, never on someone else's behalf and never by linking a decision that exists. From the command line it is `--keep current` or `--keep new`. See [Knowledge and memory](/documentation/corporate-memory).
- **From an open knowledge question.** On the [Improvement](/admin/improvement/questions) page's Open questions list, admins choose **Request a decision** on a question (or run `agnes decision-request file --open-question <question id>`). The request takes the question's wording and the domain set on the question, if any. Once it is decided, the question and every wording grouped with it move to the Decided view and link to its decision.

A decision owner answers a request in one of three ways:

- **Decide** records a new decision for it. The request closes as decided, and the open knowledge question with the same wording is marked decided, together with every wording grouped with it. A decision recorded for someone else stays pending, and the request stays open until that person confirms it.
- **Link** answers it with a decision that already exists. You need decision rights on both domains, and the decision's owners are told.
- **Decline** closes it without a decision, with a note such as "no decision needed" or "not ours".

The person who asked can also withdraw it. Everyone who asked or voted is told how it ended. A request never expires.

On [Decision requests](/decisions/requests), **To decide** lists the open requests in the domains you decide for, **Asked by me** what you asked for or voted on, and **Drafts** the requests your agents drafted for you; admins also see **All**. Open a request to vote for it (**I need this too**), confirm or discard a draft, or, as a decision owner, **Decide** it or decline it from its menu. In web chat, an agent that drafts a request shows you a card first; the draft then waits in Drafts and your Inbox until you confirm it.

When you record a decision, you can list memory notes it contradicts. Each one gets a proposal to retire it in memory review, which the owner of the note's domain approves. A decision never removes a note by itself.

## Settling something in a conversation

When your organization turns decision cards on, {{ brand }} may ask you to settle
something its knowledge has not settled, right under its answer, when your
conversation is about it. For example, {{ brand }} may know two ways to count ARR,
or use a fact nobody has confirmed. The card shows each answer with a button,
and **Not sure**, **Ask someone** and **Not me**.

- When you decide questions in that area, your answer becomes a company
  decision in your name, and {{ brand }} follows it for everyone from then on. For a
  fact, the same holds when you curate that area's knowledge. The card tells
  you which.
- Otherwise your answer goes to the people who decide: a decision request for
  two answers, or a note to the curators for a fact. {{ brand }} tells you what they
  decide. If someone answers differently after a decision, they are asked to
  look at it again.
- You are never asked about something you taught {{ brand }} yourself.
- **Ask someone** suggests up to three colleagues and says why. {{ brand }} sends
  your question only when you pick one. They see it under their next answer
  in {{ brand }}, before anything else {{ brand }} would ask them, and in the chat app they
  use with {{ brand }} when they linked one. You get a notice when they answer, are
  not sure, or pass. A question nobody answers closes after two weeks.
- A card starts small, with the question and an **Answer** button that opens it. It stays
  in its conversation until you answer it, unless you close it with **×**,
  which hides it in that conversation on this browser. A closed question stays
  open: it can come back in another conversation about it. You get at most one
  card in a conversation and three a week. **Don't ask me about this** turns
  cards off for you.
- With **Brain autopilot** on, cards are only about two versions of something,
  never about a fact nobody confirmed. A card goes to the people behind each
  version and to the owner of a metric the question names, under their answer
  in {{ brand }} when the conversation is about it. When a new statement contradicts
  a stored fact and you are not talking about it, the Brain page comment on it
  tags you, and admins see it on Decision requests. A team rule that differs
  from a definition is asked about only in a conversation about it, as without
  autopilot. It is settled when both sides pick the same
  version, or when an admin or the metric's owner answers; other answers count
  as votes. The version that loses is removed from what
  {{ brand }} knows, and the Brain page that showed the disagreement is rewritten.
- In Claude Code, an {{ brand }} workspace shows the same question after Claude's
  answer, with a link to settle it in {{ brand }}. `agnes open-items` lists what you
  may settle; `agnes open-items off` turns it off.

## From the command line

```bash
agnes decision list                          # active decisions you receive
agnes decision list --status all             # every status you can see
agnes decision show <id>
agnes decision record --title "Travel policy" --statement "Economy class for flights under 6 hours." --domain <domain id>
agnes decision record ... --decided-by <user id>      # pending until that person confirms
agnes decision confirm <id>
agnes decision reject <id> --note "Not what we agreed."
agnes decision supersede <id> --title "Travel policy" --statement "Economy class for all flights."
agnes decision retire <id> --reason "We no longer have a travel policy."
agnes decision reaffirm <id> --review-by 2027-06-30
agnes decision edit <id> --rationale "Agreed at the quarterly review."

agnes decision-request file "Which class do we book for short flights?" --domain <domain id>
agnes decision-request list                  # what you asked for or voted on, drafts included
agnes decision-request list --scope routed   # open requests in domains you decide for
agnes decision-request confirm <id>          # send a draft your agent wrote
agnes decision-request decide <id> --title "Travel class" --statement "Economy class for flights under 6 hours."
agnes decision-request decide <id> --link <decision id>
agnes decision-request decline <id> --note "No decision needed."
agnes decision-request withdraw <id> --note "Answered elsewhere."
```

Add `--json` to any of them for the raw data.
