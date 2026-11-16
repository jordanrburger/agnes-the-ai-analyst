---
title: Reporting a problem
summary: How to file an issue report, follow it up in My reports, bring colleagues in and answer reports for your team.
section: Help and privacy
order: 22
requires: issue_reports
---

Use **Report a problem** in the **Help** menu, or press `?` to open the menu.
Say what you were doing, what you expected and what happened. {{ brand }}
attaches the page, the chat you were in, your version, your browser and
window size, and recent errors to the issue report, so you don't need to.

The built-in form includes a screenshot of the page by default. Turn it off
if the page shows something you don't want to share: if your admins post new
reports to a Google Chat channel, anyone in it can open the screenshot through
a link that needs no sign-in for 30 days.

On some instances the button opens your organization's own reporting form
instead. A report sent through that form is not listed in
[My reports](/me/issues).

In a chat, you can also ask {{ brand }} to report the problem for you. An image
from the conversation can go with the report as its screenshot, and a file or
chart from it with a comment on the report: say which one.

## Following up

[My reports](/me/issues) shows each report's status and its conversation. The
**Open** filter includes reports waiting for your reply. If your reports go to
a support team, you also get a notification in your [Inbox](/inbox) when
support replies, resolves your report, waits for your answer or closes it to
replies. When a team answers your report inside {{ brand }}, you get **New
reply** when it replies and **Resolved** when it resolves the report, and its
replies carry the team's name. A report the support team resolved shows who
resolved it, or **Automation** when their system closed it automatically.

A report marked **Waiting for your reply** needs an answer from you. The
support team can mark it, and so, if your admin has turned this on, can your
admins, the team that answers it or an automated answer. You and everyone added to the report get a
notification with the same words, under **Needs you** in the [Inbox](/inbox),
until one of you replies or the report stops waiting. When the team or an admin
asked, a reply from any of you sets it back to Open.

A report may first get an automated answer: a thanks closes it, and any other
reply or **Ask for a person** sends it to the team at once. With no reply it is
resolved after 7 working days, and a reply reopens it.

You can't close your own report. If the problem is sorted, reply and say so.

You can attach up to five files to a comment, each up to 50 MB (3.5 MB on an
instance without a public https address). If your reports go to a support
team, a file over 3.5 MB reaches them as a download link that works for 30
days without signing in, so anyone who has the link can download it. A file
from support shows **On its way** until it arrives and **Removed by support**
if they took it down. If it shows **Not available**, ask support to attach it
again.

When support closes a report for good, it shows **Replies closed** and a
**Report a new problem** button. If your admin has turned on follow-up
tickets, neither shows: the reply box stays, and your reply opens a follow-up
ticket. The notification then says **Ticket closed. A reply opens a follow-up
ticket** instead of **Replies closed**.

## Duplicates

If your admin has turned on duplicates, the team that answers your report or
an admin can mark it a duplicate of another one about the same problem. Your
report is then Resolved, shows **Replies closed** and a note naming the
original, and **Open #N** opens the original. You are added to the original, so
it is also under [**Shared with me**](/me/issues?scope=shared), and you get a
"You were added to this report" notification. If you could not be added, the
note says so: report a new problem if you still need help.

## Bringing colleagues in

If your admin has turned this on, the reporter, the team that answers a
report and admins can add colleagues who use {{ brand }} under
**Participants**, up to 20 per report. **Add a participant** searches by name
or email. Someone who can't open the page the report came from can't be
added. Added people get a notification, see the report as the reporter does,
can reply, and get the same notifications. They can't add or remove others,
and can **Leave** the report. Reports others added you to are on the
[**Shared with me**](/me/issues?scope=shared) tab of My reports.

## Answering reports for your team

If your admin sends some reports to teams instead of a support team,
[My reports](/me/issues) has an
[**Assigned to my teams**](/me/issues?scope=assigned) tab. Open a report to
reply, resolve it, or reassign it to another team with a short reason. The
reporter doesn't see who had it or why it moved. You get a notification in your
[Inbox](/inbox) when a report is assigned to your team. A report filed from a page that needs a right,
such as session transcripts or the audit log, goes to the coordinators, and
can't be reassigned to a team where nobody holds that right.

If your admin has turned this on, **Mark waiting on reporter** beside
**Resolve** says you need an answer from the reporter: they get a notification,
and their reply, or **Back to open**, sets the report back to Open. It is not
offered for a report a support team handles, because support sets its status.

If your admin has turned on duplicates, use **Mark as duplicate** on a report
about the same problem as another one. It is resolved, points to the original,
and its reporter and participants join the original.

Coordinators answer the reports no other team takes. If your admin has turned
on withdrawing reports from support, coordinators and admins can withdraw one
by reassigning it to a team.

For admins, which of these settings to turn on is in
[Admin guide: setting up issue reporting](/documentation/admin-issue-reporting).

## From the command line

```bash
agnes issue report "Revenue dashboard shows zero for June" \
    --body "Opened it this morning; May looks fine."
agnes issue list                       # your open reports
agnes issue show 42                    # one report and its replies
agnes issue comment 42 "It happens in Firefox too."
agnes issue shared                     # reports others added you to
agnes issue participants add 42 dana@example.com
agnes issue participants leave 42
agnes issue assigned                   # reports assigned to your teams
```

Add `--attach-doctor` to `agnes issue report` to include a summary of your CLI
setup, for problems that only happen on your computer. It never includes your
token. The list commands show reports that are not resolved; add
`--status all` to see every one.

A team answers its reports with `agnes issue resolve`,
`agnes issue await-reporter`, `agnes issue reassign` and
`agnes issue duplicate`. Each takes `--version`, the report's version from
`agnes issue show 42 --json`, so two people acting at once can't both win.
`agnes issue --help` lists every command.
