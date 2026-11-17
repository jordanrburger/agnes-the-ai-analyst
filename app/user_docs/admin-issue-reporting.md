---
title: "Admin guide: setting up issue reporting"
summary: How issue reporting can run on your instance, which settings we recommend, how triage sends each report to the right team, and what you agree with your operator.
section: For admins
order: 25
audience: admin
requires: issue_reports
---

{{ brand }} sends each issue report to whoever should answer it: one of your
teams, your admins, or your operator's support team.

How people file and follow a report is in
[Reporting a problem](/documentation/reporting-a-problem).

## Two ways to run it

**Coordinators** are the group of your people who take every report no team
clearly takes. With no group named, the `Admin` group is the coordinators.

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
reason. Coordinators and admins can also take a report back from the support
team, and send it to the support team again. A report the support team
declines comes back to the coordinators.

A report sent to the support team tells them which team triage picked and,
when one of your people reassigned it there, that person's name, when they
did, and when the report was filed. It never carries the reason or an email
address.

Without a support team, no report is sent to one: reports go to your
admins, or through triage to your teams and coordinators.

## Where you and your teams work

| Where | Who | What it shows |
| --- | --- | --- |
| [My reports](/me/issues) | everyone | Your own reports. [**Shared with me**](/me/issues?scope=shared): reports you were added to. [**Assigned to my teams**](/me/issues?scope=assigned): the reports your team holds, or the coordinators if you are one. |
| [Inbox](/inbox) | everyone | Notifications about reports you filed or were added to, including replies and resolves from the team that answers it here, and a Needs you item when one waits for your reply. A team member gets a Needs you item for each report assigned to their team, except their own report when someone else can take it, and another when its reporter replies, with that turned on below. |
| [Issue reports](/admin/issues) | admins | Every report, its conversation, its status and who holds it. |
| [Issue triage](/admin/issues/triage), opened from [Issue reports](/admin/issues) | admins | How each team is doing, and every move between teams. |

**Shared with me** needs participants on, and **Assigned to my teams** needs
triage and team queues on (see [Decisions](#decisions)).

[Issue triage](/admin/issues/triage) shows how many open reports each team holds and how long the
oldest has waited, the reports still waiting for triage, and how often triage
was unsure or failed over the last 7 days, or since the rubric was last
saved. Its **Responder history** shows,
for a period you pick, what each team and the support team received, passed
on, declined or had withdrawn, and resolved, and each move with who made it
and when.

A reply from the support team lands in the report's conversation, on
[My reports](/me/issues) for the reporter and on
[Issue reports](/admin/issues) for admins. With withdrawing on, coordinators
also see the reports the support team holds, under
[**Assigned to my teams**](/me/issues?scope=assigned), and can reply to them.

## Reports the support team holds

While the support team holds a report, its status comes from them: you can't
resolve it or mark it waiting in {{ brand }}, and it resolves when they
resolve it. The report then shows who resolved it in the support team's
tracker, or **Automation** when one of their automations closed it, once the
tracker sends that name.

The **External tracker** panel on the report names the ticket. If sending the
report kept failing, it says **Never filed** instead: {{ brand }} stopped
trying. **Clear external link**, with a reason, clears the link to the
ticket, for a ticket that is wrong or gone. An open report is then sent to
the support team again, and a resolved one stays resolved; if the support
team still has the ticket, it links back on their next update. From the
command line:
`agnes admin issue unlink 42 --reason "<why>"`.

## Decisions

Each decision is a switch in [Instance settings](/admin/server-config),
under [Integrations › Advanced › Support](/admin/server-config/integrations#setting-features-issue-triage)
unless the table says otherwise. We
recommend all of them on except failure reports, which is your call. Say
which you want off, if any.

| Decision | Setting | While off | Needs |
| --- | --- | --- | --- |
| **Triage**: send reports to your own teams first | **Triage issue reports before the support tracker** (`issue_triage`), and a rubric | Every report goes to the support team, or stays with your admins without one. | Coordinators with at least one person, a description of each team, and one AI call per report on your instance's AI key. |
| **Team queues**: teams answer their reports without being admins | **Responder queues for issue reports** (`issue_responders`) | Only admins answer other people's reports. | Triage |
| **Replies in Needs you**: tell a team when the reporter replies | **Tell responder groups when a reporter replies** (`issue_responder_reply_items`) | A team sees a reply only when it opens the report. | Team queues |
| **Participants**: add colleagues to a report | **Participants on issue reports** (`issue_participants`) | Only the reporter, the team holding it and admins see a report. | With the support team: their side must take participants first, which your operator knows. |
| **Duplicates**: mark a report a duplicate of another | **Mark issue reports as duplicates** (`issue_duplicates`) | Duplicates are resolved by hand. | Triage, team queues and participants |
| **Quiet admin queue**: leave reports the support team holds out of the admins' Needs you | **Leave reports sent to the support tracker out of Needs you** (`admin_queue_skips_linked_reports`) | Admins get a Needs you item for every open report, including the ones the support team holds. | The support team |
| **Waiting on reporter**: mark a report as waiting on its reporter | **Mark issue reports as waiting on the reporter** (`issue_awaiting_reporter`) | Only the support team sets a report to waiting. | For teams: team queues |
| **Failure reports**: file a report on its own when the same error or tool keeps failing | **File recurring tool failures as issue reports** (`session_analysis_failure_issues`), under [Knowledge & memory › Advanced › Session analysis](/admin/server-config/knowledge#setting-session-analysis-failure-issues-enabled) | Only people file reports. | Session analysis on |

With the support team, your operator also turns on four more switches once
the support team's side handles them; they are not a decision for you:

- **Withdraw issue reports from the support tracker** (`issue_withdraw`):
  coordinators and admins can take a report back from the support team.
  Coordinators also see and reply to the reports the support team holds, and
  marking a report a duplicate while the support team holds it needs this.
- **Send released issue reports back to the support tracker**
  (`issue_relink`): they can send it to the support team again.
- **Open a follow-up ticket on a reply to a closed report**
  (`issue_reply_follow_up`): a reporter can reply after the support team
  closed a report for good.
- **Pull changes from the support tracker** (`support_pull_inbound`): for an
  instance the support team's tracker cannot reach, such as one only open
  through your VPN, {{ brand }} pulls the support team's replies and status
  changes every few minutes instead of waiting for them. The **Support
  mirror** card then shows when it last pulled them and the last error.

**Failure reports.** {{ brand }} files a report from
`system:session-analysis` when the same one of {{ brand }}'s own errors (an
approval nobody could answer, a link to an address a browser can't open, a
missing upload, a rejected sign-in to a source) or the same failing tool comes
back across several people's conversations, one report per error or tool. A
conversation is in one report only. Things a person lacked (data, access, a
connection) are not filed: you see them on Session analysis. The report holds
only the error's code, the tools, who started the conversations and counts,
never what was said; its panel lists the conversations, each opening on
[Session analysis](/admin/session-analysis), for people with Transcript
access. It gets a comment when more fail the same way. Without triage it goes
to the support team like any other report, with triage where triage sends it,
and never to the support team while super admin mode is on.

## Duplicates and participants

An admin or the team holding a report can mark it a duplicate of an open
report that is not itself a duplicate, if they may also add people to that
original: as its reporter, its team or an admin. A report with duplicates of its own can't be
marked one.

A report filed from a page that needs a right, such as a conversation
transcript or the audit log, can only take participants who hold that right.

## Issue Connectors

With **Issue Connectors** (`issue_connectors`) on, create a connector with
`agnes admin issue connector create --name <name>` and give the token it
prints to whoever runs the connector.
Name the email domains whose posters should be recognised as users with
`--domain` (repeatable, on `create` or `update`); with none, everyone posts as
an external reporter.
Admins are recognised too, but through a connector the Admin group gives them
no rights: to reply as a responder or resolve from there, they need to be in
the responder's group.
Add `--opens-threads` to have the connector open a thread for each report
filed in Agnes.
Add `--shares-people` to tell the connector the names and email addresses of
the people in the team that holds each report.
With triage and **Automated answers** (`issue_answer_first`) on,
`agnes admin issue connector update <name> --answers-first` has that connector
answer each report before it reaches its responder, and
`--answer-timeout <minutes>` sets how long a report waits for it.
Add `"sensitive": true` to a rubric responder to send its reports straight to it.

## Setting up triage

Triage reads each new report against your responders' names and descriptions
and picks one. A report it is unsure of, or cannot read, goes to the
coordinators. Reports filed before you turn the rubric on are sent as before.

**The coordinators** take every report no team clearly takes, and every report
triage is unsure of. Name a group with people in it: saving a rubric that is
on is refused while that group has nobody in it.

**Each responder team** is an existing group plus a name of up to 120
characters and a short description. They are all triage reads about the team,
so write the description for a stranger:

- what the team takes, with concrete kinds of report;
- what it does not take, naming the team that does;
- up to 2,000 characters.

**The support team**, when you have one, is one more responder, with an entry
your operator provides. A rubric names it at most once, and holds at most 50
responders.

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
your operator gives you goes into `responders` as it is. A responder's `id` is
up to 64 lowercase letters, digits, `-` or `_`, starting with a letter or
digit; `default` is taken by the coordinators.

With `"enabled": false` the rubric is saved but not used: new reports go out
as without triage, and only admins answer other people's reports. Removing a
team from the rubric, or deleting its group, hands its open reports to the
coordinators.

Your operator saves the first rubric for you. To change it later, edit the
file and save it again with `agnes admin issue rubric set rubric.json`;
`agnes admin issue rubric show` prints the one in use. The rubric replaces the
whole previous one each time, and is set only from the command line.

Two settings next to the switches tune triage:

- **Issue triage model** (`issue_triage.model`): a model set here wins,
  unless **Model routes** has a route for issue triage. Left
  blank, triage uses Claude Sonnet 5.5 when your instance's AI provider is
  Anthropic or Vertex, or your instance's default AI model when Sonnet 5.5
  isn't available there; on any other provider, your instance's default AI
  model.
- **Issue triage confidence threshold** (`issue_triage.confidence_threshold`,
  default 0.6): a pick below it goes to the coordinators.

Each report costs one call on your instance's AI key.

With triage, a report filed from a page that shows conversation transcripts or
the audit log, and a failure report session analysis filed with conversation
links in it, skips triage and goes
straight to the coordinators, and it can't be reassigned to a team where nobody
holds the right to see it. While [super admin mode](/documentation/admin-access#super-admins-content-admins-and-the-two-rights)
is on, such a report also never goes to the support team.

## From the command line

Admins work any report with `agnes admin issue list`, `show`, `reply`,
`resolve`, `await-reporter` and `unlink`. `agnes admin issue triage-health`
and `agnes admin issue triage-history` show what the
[Issue triage](/admin/issues/triage) page shows.

A team answers the reports assigned to it with `agnes issue assigned`,
`agnes issue resolve`, `agnes issue await-reporter`, `agnes issue reassign`
and `agnes issue duplicate`. Each of the last four takes `--version`, the
report's version from `agnes issue show 42 --json`, so two people acting at
once can't both win.

The chat and MCP clients have the same actions as tools, such as
`issue_queue_list`, `issue_reply`, `issue_reassign` and
`issue_mark_duplicate`. The rubric has no tool: it is set only with
`agnes admin issue rubric set`.

## What you agree with your operator

Your operator does the setup. You tell them:

1. **Which way you run it:** your own support only, or with the support team.
2. **Your coordinators:** a group name and the people in it.
3. **Your teams:** for each, a name, its people, and what it takes and does
   not take.
4. **Any decision above you want off.** Otherwise all are on except failure
   reports, which is your call.

Your operator then creates the groups, writes the rubric, turns the settings on
in the right order and checks the first reports with you. Groups are explained
in [Admin guide: people, groups and access](/documentation/admin-access).

## Tips

- For the first week, watch [Issue triage](/admin/issues/triage). Many unsure picks mean a team's
  description is too vague: rewrite it and save the rubric again.
- Name the team that does take a kind of report in every "does not take"
  line. Triage then has somewhere to send it other than the coordinators.
