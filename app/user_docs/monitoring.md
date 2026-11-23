---
title: Monitored indicators
summary: Follow shared and personal business numbers and see what their context suggests needs attention.
section: Getting started
order: 16
requires: monitored_indicators
---

Ask {{ brand }} to monitor a business number, such as margin against plan.
It can use an existing metric or a number published by a report or Artifact.
You can follow a shared indicator set and add personal indicators of your own.
The same saved results are available on [Home](/dashboard) and to an external
agent connected through MCP.

A set can contain up to 100 indicators. A report query provides one numeric
result, optionally with a unit and comparisons, or a time series with distinct
dated periods. If a source becomes unavailable, other usable indicators in
the set can still be assessed.

## Numbers and their meaning

Each indicator shows its value, source, period and available comparisons.
Missing plan data is not invented. Verification tells you about the number's
definition and provenance; the agent's assessment tells you what it thinks
the number means in its business context. An unverified indicator can be
monitored while its definition awaits human approval.

Monitoring runs daily by default, or on a schedule its owner chooses. Its
owner can also choose **Evaluate now**. Reading Home or asking for the latest
result reads the saved assessment and its age, without starting another run.
Missing data, old data and a failed evaluation are shown explicitly.

If several sets follow the same number, Home shows one card using the freshest
saved numeric observation and its age. An unavailable observation does not
replace that number; it remains visible in the relevant set's assessment.
Each set keeps its own assessment and its age.

A shared set uses a common value and context available to its whole group
audience. Following it does not give you access to its sources. If a number
differs according to each person's row access and no common source is
available, follow it personally instead.

The owner of a shared set must remain a member of its audience. Removing that
membership makes the shared results unavailable until the set is reconfigured.

## Findings that need attention

A continuing concern stays one finding as evaluations update it. Acknowledge
it when you have seen it or snooze it until a future time. These actions affect
only your view; they do not resolve the business concern for the group.
A material change can bring it to your attention again. A failed evaluation
does not mean an old concern has disappeared.

## Set up monitoring

Use chat or a connected external agent to create or change a set, its sources,
context, cadence or evaluator. {{ brand }} is the default evaluator; its owner
can select another permitted agent. On Home, follow or remove indicators,
read explanations and use the available evaluation and finding actions.
Monitored numbers share the existing **Your numbers** section. Your existing
pins are included automatically; pinning a number starts its personal monitoring
and unpinning stops it. Shared sets remain available to follow separately.
Findings reach your
existing Inbox and Your day. An Inbox alert names the number, says what {{ brand }}
found and, for a shared set, which set and whose it is; once it no longer
needs attention it moves to Updates. Opening or reading an Inbox item is
separate from acknowledging the finding's current revision.

Before a check reads a number from a shared report, it asks the report to
refresh if its data is older than half the number's freshness limit. The
report's own refresh interval and daily limit still apply, so when the report
cannot refresh yet, the check judges the data it already has.

External agents can discover your followed priorities and new findings when
they start working with {{ brand }}. They can manage monitoring on your
instruction through the `monitoring_*` MCP tools. Merely reading or mentioning
a finding never acknowledges it on your behalf.
After telling you about a finding, an external agent should record that exact
revision as delivered. This avoids repeating the same update; it does not
acknowledge or snooze the concern. Reading a finding alone is not delivery.

Use your own sign-in, personal access token or personal MCP connection for
personal monitoring. A chat with an agent you own can manage it when that
agent has full access; an agent with restricted permissions can work with
permitted shared sets. Using an Artifact as a source also follows
the instance's existing **Agent artifact reach** setting and its sharing rules.

In the CLI, use `agnes monitoring --help`. For example,
`agnes monitoring sets list`, `agnes monitoring brief margin --json`, and
`agnes monitoring evaluate <set-id>` read or evaluate your saved monitoring.
