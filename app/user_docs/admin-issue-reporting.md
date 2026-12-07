---
title: "Admin guide: setting up issue reporting"
summary: How issue reporting runs on your instance, how triage sends each report to the right team, and what you agree with your operator.
section: For admins
order: 25
audience: admin
requires: issue_reports
---

{{ brand }} sends each issue report to whoever should answer it: one of your
teams, your admins, or your operator's support team. How people file and
follow a report is in [Reporting a problem](/documentation/reporting-a-problem).

## Two ways to run it

**Coordinators** are the group of your people who take every report no team
clearly takes, and any kind of report the rubric gives them on purpose. With no group named, the `Admin` group is the coordinators.

| | Your own support only | With the support team (recommended) |
| --- | --- | --- |
| Who answers | Your admins, or with triage your teams and coordinators. | The support team for problems with {{ brand }} itself; your teams and coordinators for your data, definitions, pipelines and access. |
| Triage | Optional. | Strongly recommended: without it every report goes to the support team, including the ones only your people can answer. |

## How a report travels

With triage, each new report waits a moment while {{ brand }} picks who
answers it: one of your teams, your coordinators, or the support team. A
report that fits no team clearly, or that triage is unsure of or cannot read,
goes to the coordinators.

Coordinators and teams pass a report on with **Reassign to**, giving a short
reason. Coordinators and admins can also take a report back from the support
team, and send it there again. A report the support team declines comes back
to the coordinators.

A report sent to the support team names the team triage picked and, when one
of your people reassigned it there, who and when. It never carries the reason
or an email address.

## Where you and your teams work

- [My reports](/me/issues), for everyone: their own reports and, with triage
  on, [**Assigned to my teams**](/me/issues?scope=assigned) for the reports
  their team holds, or the coordinators if they are one.
- [Inbox](/inbox), for everyone: notifications about reports they filed or
  were added to. A team
  member also gets a Needs you item when a report is assigned to their team
  and when its reporter replies.
- [Issue reports](/admin/issues), for admins: every report, its conversation,
  its status and who holds it, searched by title, message, reporter or
  number (`#42`). The number beside the title counts the reports that match.
  **Filter** narrows it by status (each alone or together, anything not resolved by default), team
  (while triage is on, including **Waiting for triage** and **No team** for
  reports filed while it was off), category (with **No category**), reporter,
  **Parked** (while a send to the support tracker has failed) or when it was created,
  each choice showing how many reports it would leave, **Display** orders it by
  last activity or by when it was created, and the page address keeps both. The
  Team column reads **Waiting for triage** while triage is still choosing. After a reporter or commenter’s account is deleted, their
  reports and comments show **Deleted user**. The recorded addresses are
  kept in the report history.
- [Issue triage](/admin/issues/triage), for admins: each team's open reports
  and oldest wait, the reports waiting for triage, and how often triage was
  unsure or failed. Its **Responder history** lists every move between teams
  and the support team, with who made it and when.

## Reports the support team holds

Coordinators see the reports the support team holds under
[**Assigned to my teams**](/me/issues?scope=assigned), and can reply to them.

While the support team holds a report, they set its status: you can't resolve
it or mark it waiting in {{ brand }}.

The **External tracker** panel names the ticket, or says **Never filed** when
sending kept failing. **Clear external link**, with a reason, clears a link to
a ticket that is wrong or gone: an open report is sent to the support team
again, a resolved one stays resolved. From the command line:
`agnes admin issue unlink 42 --reason "<why>"`.

## Decisions

**Triage** is the setting **Triage issue reports before the support tracker**
(`features.issue_triage`) under
[Integrations › Advanced › Support](/admin/server-config/integrations#setting-features-issue-triage),
plus a rubric. With it, your teams answer reports without being admins and
mark duplicates; without it, only admins answer other people's reports. It
costs one AI call per report on your instance's AI key.

**Failure reports** come with session analysis: wherever it is on,
{{ brand }} files a report from `system:session-analysis` when the same one of
its own errors or the same failing tool comes back across several people's
conversations: one report per error or tool, a conversation in one report
only, and a comment when more fail the same way. What a person lacked (data,
access, a connection) is not filed: see [Session analysis](/admin/session-analysis).
Neither is an action that changes something and was refused because the run
had nobody to approve it, since that is the approval working as designed; a
lookup refused that way is still filed. Without a support tracker configured,
the reports stay in [Issue reports](/admin/issues); an issues webhook, if you
set one (`issues.webhook_url`), still gets its short summary of each. The
report holds only the error's code, the tools, who started the conversations
and counts, never what was said; people with Transcript access open each
conversation from its panel. Whether it goes to the support team is
**Send failure reports to support** under
[Integrations › Advanced › Support](/admin/server-config/integrations#setting-support-session-analysis-reports):
choose **Send them** only if the support team may read your conversations. One
with conversation links skips triage (see [Setting up triage](#setting-up-triage)).

## Issue Connectors

Create an Issue Connector on [Issue Connectors](/admin/issues/connectors) with
**New Issue Connector** and give the token it shows once to whoever runs it.
**Rotate token** there replaces it and stops the old one. Name the email
domains whose posters should be recognised as users; with none, everyone
posts as an external reporter. Through an Issue Connector, admins act only as
members of their responder groups.
The list marks an Issue Connector that is on, not paused and has an active
service account **Feed stalled** when it has not read its feed for 15 minutes
(it reads it every minute), or has not read it at all within 15 minutes of
being created.

**Most reports a minute** and **Most comments a minute** in **Edit** cap what
an Issue Connector may send; over the reports cap twice in a short time, its
filing pauses until an admin chooses **Resume filing** on its row.
**Resync…** has it read its feed over from the start and catch up each
report's thread.

**Open a thread for each report filed here** has it open a thread for each
report filed in {{ brand }}; the report form then says it is also posted
there. **Share people with this Issue Connector** tells it the names and email
addresses of the people in the team that holds each report and the reporter's
email. With triage on, **Answer each report first** has that Issue Connector
answer each report before it reaches its responder, and the minutes beside it
set how long a report waits for it. Change these with **Edit** on its row, or
with `agnes admin issue connector update <name>`.

## Setting up triage

**The coordinators** are a group with people in it: a rubric that is on can't
be saved while that group is empty. To have them take a kind of report on
purpose, such as a request only an admin can carry out, describe it in
`coordinators_description` instead of adding a "Does not take" line to every
team.

**Each responder team** is an existing group plus a name and a description,
all triage reads about it. Write the description for a stranger:

- what the team takes, with concrete kinds of report;
- what it does not take, naming the team that does.

An example rubric:

```json
{
  "enabled": true,
  "coordinators_group_id": "<id of your coordinators group>",
  "coordinators_description": "Requests only an admin can carry out, such as moving a data app to another owner.",
  "responders": [
    {
      "id": "finance-data",
      "kind": "group",
      "group_id": "<id of your Finance data group>",
      "name": "Finance data",
      "description": "Revenue, margin and cost figures, finance tables and their definitions. Does not take: pages that do not load (the support team), access to tables (the coordinators)."
    }
  ]
}
```

`agnes groups list` prints each group's id. With the support team, add the
entry your operator gives you to `responders` as it is. Add
`"sensitive": true` to a responder to send its reports straight to it, without
an automated answer first.

With `"enabled": false` the rubric is saved but not used: new reports go out
as without triage. Removing a team from the rubric, or deleting its group,
hands its open reports to the coordinators.

To change the rubric, edit the file and save it with
`agnes admin issue rubric set rubric.json`; `agnes admin issue rubric show`
prints the one in use. Each save replaces the whole rubric.

Next to the triage setting, **Issue triage model** (`issue_triage.model`)
picks the model: left blank, triage uses a default model for your AI
provider. A route for issue triage in **Model routes** wins either way. A
pick below **Issue triage confidence threshold**
(`issue_triage.confidence_threshold`, default 0.6) goes to the coordinators.

A report filed from a conversation transcript or audit log page, and a failure
report with conversation links, skips triage and goes to the coordinators. It
can't move to a team, or take a participant, without the right to see it, and
never goes to the support team while
[super admin mode](/documentation/admin-access#super-admins-content-admins-and-the-three-rights)
is on.

## From the command line

Admins work any report with `agnes admin issue list`, `show`, `reply`,
`resolve`, `await-reporter` and `unlink`. `agnes admin issue triage-health`
and `triage-history` show what [Issue triage](/admin/issues/triage) shows. A team's commands are under
`agnes issue --help`.

`agnes admin issue list --limit` requires a value of at least 1. The server
caps the list at 500 reports.

The text output shows **Deleted user** for a removed reporter or commenter.
Use `agnes admin issue list --json` for recorded reporter addresses and other
values shortened with an ellipsis in the table. JSON also includes an
account's deletion status when available.

Chat and MCP clients have the same actions as tools, such as
`issue_queue_list`, `issue_reply`, `issue_reassign` and
`issue_mark_duplicate`.

## What you agree with your operator

Your operator does the setup. Tell them:

1. **Which way you run it:** your own support only, or with the support team.
2. **Your coordinators:** a group name and the people in it.
3. **Your teams:** for each, a name, its people, and what it takes and does
   not take.
4. **Whether you want triage.** Failure reports need no decision: they come
   with session analysis.

They then create the groups, write the rubric, turn triage on and check the
first reports with you. Groups are explained in
[Admin guide: people, groups and access](/documentation/admin-access).

## Tips

- For the first week, watch [Issue triage](/admin/issues/triage). Many unsure
  picks mean a team's description is too vague: rewrite it and save the rubric
  again.
