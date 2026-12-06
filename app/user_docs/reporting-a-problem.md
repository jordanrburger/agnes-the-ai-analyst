---
title: Reporting a problem
summary: How to file an issue report, follow it up, bring colleagues in and answer reports for your team.
section: Help and privacy
order: 22
requires: issue_reports
---

Use **Report a problem** in the **Help** menu, or press `?` to open it.
Say what you were doing, what you expected and what happened. {{ brand }}
attaches the page, the chat you were in, your version, your browser and
recent errors.

If a server error shows a **Reference**, include it in your report. For an API
or MCP request, use the `X-Request-ID` response header. The JSON error body
carries the same value as `request_id` for standard {{ brand }} errors.
For SCIM and errors relayed from another service, use the response header.

The form includes a screenshot of the page by default. Turn it off if the page
shows something you don't want to share: on some instances, anyone in the
chat channel your admins post reports to can open it without signing in for
30 days.

On some instances the button opens your organization's own form instead, and
those reports are not listed in [My reports](/me/issues).

In a chat, you can also ask {{ brand }} to report the problem for you, and say
which image, file or chart from the conversation to include.

## Following up

[My reports](/me/issues) shows each report and its conversation, and
**Discussed in** with a link when the report is also discussed in a chat tool.
Search it by words from a report's title or message, or by its number (`#42`).
The number beside the title counts the reports that match. **Filter** narrows the
list by status (each alone or together, anything not resolved by default), category or when a report was
created, **Display** orders it by last activity or by when it was created, and the
page address keeps both, so a copied link opens the same list. You
get a notification in your [Inbox](/inbox) when your report gets a reply, is
resolved, waits for your reply or is closed to replies.

A report marked **Waiting for your reply** stays under **Needs you** in the
[Inbox](/inbox) of everyone on it until one of you replies or it stops
waiting. When someone in
{{ brand }} asked, a reply sets it back to Open; when the support team asked,
they set its status.

A report may first get an automated answer, marked **Automated**: a thanks closes it, and any other
reply or **Ask for a person** sends it to a person. With no reply it is
resolved after 7 working days, and a reply reopens it.

You can't close your own report: reply that it is sorted. When
support closes a report for good, your reply opens a follow-up ticket.

You can attach up to five files to a comment, each up to 50 MB, or 3.5 MB on
some instances. If your report goes to a support team, a file over 3.5 MB
reaches them as a link that anyone holding it can open for 30 days.

## Duplicates

A report can be marked a duplicate of another one about the same problem. It
is then resolved, **Open #N** opens the original, and you are added to the
original under [**Shared with me**](/me/issues?scope=shared). If you could not
be added, the note says so: report a new problem if you still need help.

## Bringing colleagues in

The reporter, admins and the team that answers a report can add colleagues
under **Participants**, up to 20 per report. Added people see the report as
the reporter does, get the same notifications and can reply or **Leave**,
but can't add others.

## Answering reports for your team

If your team answers reports, [My reports](/me/issues) has an
[**Assigned to my teams**](/me/issues?scope=assigned) tab, and you get a
notification when a report is assigned to your team. Open a report to reply,
resolve it, or reassign it to another team with a short reason; the reporter
doesn't see who had it or why it moved.

**Mark waiting on reporter** asks the reporter for an answer; their reply, or
**Back to open**, sets the report back to Open. **Mark as duplicate** resolves
a report, points it to the original and adds its people there. The number you
type shows the original's title, status and team before you confirm.

Coordinators answer the reports no other team takes, and with admins can
take a report back from support by reassigning it.

Admins set this up with
[Admin guide: setting up issue reporting](/documentation/admin-issue-reporting).

## From the command line

```bash
agnes issue report "Revenue dashboard shows zero for June"
agnes issue list
agnes issue comment 42 "It happens in Firefox too."
```

`--attach-doctor` on `agnes issue report` adds a summary of your CLI setup,
never your token. `agnes issue --help` lists every command.

`agnes issue list`, `agnes issue shared`, and `agnes issue assigned` require
`--limit` to be at least 1. The server caps each list at 500 reports.
