---
title: "Admin guide: setting up issue reporting"
summary: How issue reporting can run on your instance, which settings we recommend, how triage sends each report to the right team, and what you agree with your operator.
section: For admins
order: 25
audience: admin
requires: issue_reports
---

{{ brand }} runs issue reporting one of two ways: your own people answer every
report and none goes to a support team, or reports can also reach your
operator's support team. With the support team, the recommended setup is
triage and the decisions below on. Your operator does most of the setup; you
agree with them what it should be.

How people file and follow a report is in
[Reporting a problem](/documentation/reporting-a-problem).

## Two ways to run it

| | Your own support only | With the support team (recommended) |
| --- | --- | --- |
| Where reports go | No report goes to a support team. | Problems with {{ brand }} itself go to the support team; the rest stays with your people. |
| Who answers | Your admins, or with triage your teams and coordinators. | The support team for {{ brand }} itself; your teams and coordinators for your data, definitions, pipelines and access. |
| Triage | Optional: sends reports to the right one of your own teams. | Strongly recommended. Without it every report goes to the support team, including the ones it cannot answer: who may see which data, what a number means, your own pipelines. |
| Setup | Your admins, or your operator. | Your operator, from what you agree with them. |

## How a report travels

Without triage, every report goes to the support team. With triage, each new
report waits a moment while {{ brand }} picks who answers it: one of your
teams, your coordinators, or the support team. A report that fits no team
clearly, or that triage is unsure of, goes to the coordinators. Only a report
triage gives the support team is sent there.

Coordinators and teams pass a report on with **Reassign to**, giving a short
reason. Coordinators can also take a report back from the support team, and
send it to the support team again. A report the support team declines comes
back to the coordinators.

A report sent to the support team tells them which team triage picked and,
when one of your people reassigned it there, that person's name, when they
did, and when the report was filed. It never carries the reason or an email
address.

Without a support team, no report is sent to one: reports go to your
admins, or through triage to your teams and coordinators.

## Where you and your teams work

| Where | Who | What it shows |
| --- | --- | --- |
| [My reports](/me/issues) | everyone | Your own reports and their conversation. **Shared with me**, with row 3 below on: reports you were added to. **Assigned to my teams**, with rows 1 and 2 on: the reports your team, or the coordinators if you are one, holds. |
| [Inbox](/inbox) | everyone | A notification when the support team replies to a report you are on or changes its status, when a report you are on waits for your reply, and when someone adds you to a report. A team member also gets a Needs you item for each report assigned to their team. |
| [Issue reports](/admin/issues) | admins | Every report, its conversation, its status and who holds it. |
| Issue triage, opened from the Issue reports page (`/admin/issues/triage`) | admins | How many open reports each team holds and how long the oldest has waited, the reports still waiting for triage, and how often triage was unsure or failed over the last 7 days (or since the rubric was last saved). **Responder history**: for a period you pick, what each team and the support team received, passed on, declined or had withdrawn, and resolved, and every move with who made it and when; search the moves by report title or `#number`, and filter them by team or by kind of move. |

From the command line: `agnes issue assigned` lists the reports assigned to
your teams; `agnes admin issue triage-health` and
`agnes admin issue triage-history` show what the Issue triage page shows, and
`agnes admin issue rubric show` prints the rubric in use.

A reply from the support team lands in the report's conversation, on My
reports for the reporter and on Issue reports for admins. Once coordinators can
take reports back (see [Decisions](#decisions)), coordinators also see the reports the support team holds,
under **Assigned to my teams**, and can reply to them.

## Decisions

Each decision is a switch in [Instance settings](/admin/server-config). The
recommendation is rows 1 to 5 and 7 on; row 6 is your call. Say which you want
off, if any.

| # | Decision | Setting | Recommended | While off | Needs |
| --- | --- | --- | --- | --- | --- |
| 1 | Send reports to your own teams first | `issue_triage` and a rubric | on | Every report goes to the support team, or stays with your admins without one. | Coordinators with at least one person: a group you name, or the `Admin` group; a description of each team; one AI call per report on your instance's AI key. |
| 2 | Teams answer their reports without being admins | `issue_responders` | on | Only admins answer other people's reports. | 1 |
| 3 | Add colleagues to a report | `issue_participants` | on | Only the reporter, the team holding it and admins see a report. | With the support team: their side must take participants first, which your operator knows. |
| 4 | Mark a report a duplicate of another | `issue_duplicates` | on | Duplicates are resolved by hand. | 1, 2 and 3 |
| 5 | Leave reports the support team holds out of the admins' Needs you | `admin_queue_skips_linked_reports` | on | Admins get a Needs you item for every open report, including the ones the support team holds. | The support team |
| 6 | File a report on its own when the same tool keeps failing | `session_analysis_failure_issues` (**failure_issues** under session analysis) | your call | Only people file reports. | Session analysis on. |
| 7 | Mark a report as waiting on its reporter | `issue_awaiting_reporter` | on | Only the support team sets a report to waiting. | For teams: 2 |

With the support team, your operator also turns on three more switches once
the support team's side handles them, and they are not a decision for you:
coordinators can take a report back from the support team (`issue_withdraw`)
and send it to the support team again (`issue_relink`), both with rows 1 and 2
on, and a reporter can reply after the support team closed a report for good,
which opens a follow-up (`issue_reply_follow_up`). Taking reports back also
lets coordinators see and reply to the reports the support team holds, and
marking a duplicate of such a report needs it, since that takes the duplicate
back from the support team.

**About row 6.** With it on, {{ brand }} also files a report when the same
tool keeps failing, or the assistant keeps being unable to do something in the
same Conversation Topic, across several people's conversations. Such a report
is from `system:session-analysis`, links each conversation on
[Session analysis](/admin/session-analysis), and gets a comment when more
conversations fail the same way. Without triage it goes to the support team
like any other report; with triage, triage picks who answers it. While super
admin mode is on, it never goes to the support team (see
[Setting up triage](#setting-up-triage)).

## Setting up triage

Triage reads each new report against your responders' names and descriptions
and picks one. A report it is unsure of, or cannot read, goes to the
coordinators. Reports filed before you turn the rubric on are sent as before.

**The coordinators** take every report no team clearly takes, and every report
triage is unsure of. Name a group with people in it: saving a rubric that is
on is refused while that group has nobody in it. With no group named, the
`Admin` group is the coordinators.

**Each responder team** is an existing group plus a name and a short
description. They are all triage reads about the team, so write the
description for a stranger:

- what the team takes, with concrete kinds of report;
- what it does not take, naming the team that does;
- up to 2,000 characters.

**The support team**, when you have one, is one more responder, with an entry
your operator provides. A rubric names it at most once.

An example rubric, with one team of your own:

```json
{
  "enabled": true,
  "coordinators_group_id": "<id of your coordinators group>",
  "responders": [
    {
      "id": "finance-data",
      "kind": "group",
      "group_id": "<id of your Finance data group>",
      "name": "Finance data",
      "description": "Questions about revenue, margin and cost figures, finance tables and their definitions, and finance reports that look wrong. Does not take: errors or pages that do not load (the support team), access to tables (the coordinators)."
    }
  ]
}
```

`agnes groups list` prints each group's id. With the support team, the entry
your operator gives you goes into `responders` as it is. A responder's `id` is up
to 64 lowercase letters, digits, `-` or `_`, starting with a letter or digit;
`default` is taken by the coordinators.

Your operator saves the first rubric for you. To change it later, edit the
file and save it again with `agnes admin issue rubric set rubric.json`;
`agnes admin issue rubric show` prints the one in use. The rubric replaces the
whole previous one each time.

Two settings under **issue_triage** in
[Instance settings](/admin/server-config) tune it: `issue_triage.model` (left
blank, Claude Sonnet 5.5 when your instance uses Anthropic or Vertex as its
AI provider, otherwise your instance's own model) and `issue_triage.confidence_threshold` (default 0.6; a
pick below it goes to the coordinators). Each report costs one call on your
instance's AI key.

While [super admin mode](/documentation/admin-access#super-admins-content-admins-and-the-two-rights) is on, a report filed from a page that shows
conversation transcripts or the audit log, and a report session analysis
files, never goes to the support team. With triage, it skips triage and goes
straight to the coordinators.

## What you agree with your operator

Your operator does the setup. You tell them:

1. **Which way you run it:** your own support only, or with the support team.
2. **Your coordinators:** a group name and the people in it.
3. **Your teams:** for each, a name, its people, and what it takes and does
   not take.
4. **Any decision above you want off.** Otherwise rows 1 to 5 and 7 are on.

Your operator then creates the groups, writes the rubric, turns the settings on
in the right order and checks the first reports with you. Groups are explained
in [Admin guide: people, groups and access](/documentation/admin-access).

## Tips

- For the first week, watch Issue triage. Many unsure picks mean a team's
  description is too vague: rewrite it and save the rubric again.
- Name the team that does take a kind of report in every "does not take"
  line. Triage then has somewhere to send it other than the coordinators.
