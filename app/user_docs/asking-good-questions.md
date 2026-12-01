---
title: Asking good questions
summary: How to phrase questions so {{ brand }} gets them right, and how to check where an answer came from.
section: Getting started
order: 20
---

{{ brand }} answers best when it knows exactly what you mean. It can look up
your organization's tables, official metric definitions and documents, but it
cannot read your mind about which time period, which customers or which
version of a metric you had in view. This page covers how to ask, how to read
the answer, and how to check it.

## Be specific

A good question names three things: **what** you want to measure, **over
which period**, and **for whom**.

- **The metric.** "Revenue" can mean booked, invoiced, recognized or net of
  refunds. Say which one, or ask {{ brand }} to use the official definition.
- **The time range.** "Last month", "Q2 2026", "the 90 days to yesterday".
  If you say "this year" or "this quarter", {{ brand }} counts up to today,
  not to the end of the period, and says so.
- **The segment.** A region, product line, customer tier, team or channel.

You can also say how you want the answer shaped: "one number", "a table by
month", "a chart", "the top 10".

## Ask for the official definition

Your organization can record the canonical definition of a business metric
once, so everyone computes it the same way. {{ brand }} is set up to look for
that definition before calculating a metric, and to adapt it rather than
invent its own. You can make this explicit:

- "Use our official definition of monthly recurring revenue."
- "What is our definition of an active user, and which table does it use?"
- "Is there a registered metric for churn? Show me its rules."

You can browse the definitions yourself on the
[Semantic layer](/semantic-layer) page — its [metrics](/semantic-layer?tab=all_metrics)
and [glossary](/semantic-layer?tab=all_glossary) views list every metric and
business term your organization has recorded. More in
[Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## Check where an answer came from

Every answer that reports a figure ends with a **Sources** row under it. It
lists:

- the **tables** the figure was computed from,
- the **metric definitions** and **glossary terms** it relied on,
- the **documents** it read,
- the **artifacts** it read (if your instance has Artifacts turned on),
  shown by title with the version read and, for a live-data query, when
  its data was last computed — see
  [Artifacts in a conversation](/documentation/chats#artifacts-in-a-conversation),
- the **corporate-memory items** it relied on, shown by title, whether it
  searched for them or already had them when the conversation started. An
  item appears only if it was given to this conversation and you can still
  see it.

Each source is a chip you can click — a table opens its page, a metric or
term opens it in the Semantic layer, an artifact opens the published page. A
corporate-memory item's chip only names the item; it does not open anything.
{{ brand }} checks each listed source against
what it actually ran during that answer: a source that nothing in the answer
touched is marked with a warning as unverified. An answer that shows a figure
but declares no source shows **none declared** in its Sources row. Treat both as
a prompt to ask a follow-up question.

Next to the sources there may also be an **Assumptions** toggle, collapsed by
default. It lists choices the answer depended on — a date range, a filter, a
column used as a stand-in — each with where the choice came from: your
question, a definition, the data itself, or {{ brand }}'s own judgment, plus a
one-line reason. Open it whenever a number surprises you; the assumption
marked as {{ brand }}'s own judgment is usually the one worth questioning.

You can always ask directly:

- "Which table did that number come from?"
- "Show me the SQL you ran."
- "What did you assume about the date range?"

## Iterate

Treat a conversation as a working session, not a single shot. Start broad,
then narrow:

1. "How did revenue develop over the last 12 months?"
2. "Break that down by region."
3. "Why did Europe drop in March? Check refunds."
4. "Exclude internal test accounts and redo the chart."

{{ brand }} keeps the whole conversation in view, so you do not need to
repeat what you already said. After most answers it suggests two likely next
questions as buttons — click one to send it as-is. If a conversation has
wandered far from where it started, starting a [new chat](/chat) with a
clear, complete question often gives a cleaner answer.

## Ask for the format you need

{{ brand }} can hand results back in several forms. Just ask:

| Ask for | What you get |
|---|---|
| "…as a table" | A table in the answer. |
| "…as a chart" / "plot it by week" | A chart drawn directly in the conversation. |
| "…draw how these fit together" | A diagram you can expand, copy or download. |
| "…as an Excel file" / "export to CSV" | A file you can download or save to your Library. |
| "…as a slide deck" / "a Word summary" | A document file, also delivered as a download. |

Files appear in the conversation's **Files** panel (on the Agents page, the
agent panel's **Outputs** card). See
[Chats, files and sharing](/documentation/chats) for details.

## When it says it cannot see something

Access is **per person**. Your admins decide which data, documents and tools
each group can use, and {{ brand }} works only with what *you* have been
given. If it says it cannot find a table, cannot open a document, or got an
access refusal, that is usually an honest answer about your access, not a
bug. What to do:

1. Check the [Library](/library). If the data is listed but not yet added,
   add it.
2. If it is not in the Library at all, you have not been given access. Ask
   your admin, naming the data you need and why.
3. Try different words. A document search that finds nothing is more often a
   wording miss than a missing permission — describe the document another
   way, or name the folder or source it lives in.

## Verify numbers that matter

{{ brand }} is careful, but it is still an AI. Before a number goes into a
report, a decision or an email:

- **Check the sources row.** A figure with no source, or with an unverified
  source, needs a follow-up.
- **Check the assumptions.** Especially date ranges, what was excluded, and
  anything marked as {{ brand }}'s own judgment.
- **Sanity-check against a number you know.** Ask for last year's total, or
  a figure from a report you trust, and compare.
- **Numbers from a dashboard.** If you are asking about a figure you saw in
  a dashboard or another app, say which one. {{ brand }} cannot see how that
  report builds its number, so it will pick the closest official metric and
  tell you it is a best match.
- **Say when something is wrong.** Tell {{ brand }} in the conversation — it
  can offer to report a wrong answer or a missing definition so it gets
  fixed. You can also react to the message with 👍 or 👎 (hover it, or
  right-click it), which rates the answer too.

## Good and weak questions

| Weak | Better | Why |
|---|---|---|
| "How are sales?" | "What was total invoiced revenue by month for the last 6 months, using our official revenue metric?" | Names the metric, period and definition. |
| "Show me customers." | "How many active customers did we have at the end of each quarter in 2026, split by plan tier?" | "Show me" a whole table is slow and unreadable; a count by segment answers a question. |
| "Why is churn up?" | "Churn rose in August. Compare August with July by plan tier and region, and show which segment moved most." | Gives a starting point and a concrete comparison to run. |
| "Make a report." | "Make a one-page Word summary of Q3 pipeline by stage, with a chart of weekly new deals." | Says the format and the content. |
| "What does the contract say?" | "In our vendor contract with Example Ltd, what are the termination terms? Quote the clause." | Names the document and asks for the exact wording. |
| "Is this right?" | "Which table and filters did you use for that number? What did you assume about the date range?" | Asks for the provenance you can actually check. |

## Tips

- One question per message works better than five at once.
- Use your organization's own words for things — the glossary is built from
  them.
- Type `/` at the start of the message box to see the skills and commands
  available to you.
- Keep a conversation that worked: pin it in [Chats](/chats) and come back
  to it next month.
