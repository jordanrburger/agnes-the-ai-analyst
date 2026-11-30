---
title: "Admin guide: Claude Enterprise usage"
summary: How to bring per-user token usage and engagement from your Claude Enterprise organization into {{ brand }}, and how to let each person see only their own rows.
section: For admins
order: 55
audience: admin
---

This page takes an admin from nothing to tables that answer "how many tokens
did I use last week, by product" for every person with a Claude Enterprise
seat. The data comes from the Claude Enterprise Analytics API: usage and
activity counts only, never the text of a prompt or a reply.

## What you get

Two tables, refreshed on the sync schedule:

- `claude_enterprise_usage_daily`: one row per UTC day, user, product and
  model, with uncached input, cache creation, cache read and output tokens,
  the total and the number of requests. Products include chat, Cowork,
  Claude Code, Office and Claude in Chrome.
- `claude_enterprise_engagement_daily`: one row per UTC day and user, with
  counts of chat messages, Claude Code sessions, commits, pull requests and
  lines of code added and removed, Cowork sessions and messages, and Office
  and Design messages.

Usage and cost figures are revised by Anthropic until about 7 days after the
end of the month, so each run re-pulls the last 2 days (the whole previous
month during the first week of a month) and keeps older rows. Engagement for a
day arrives about a day late. The first run pulls the last 30 days; after that
the daily sync keeps the tables current.

Usage that Anthropic cannot attribute to a person has no email and is only
visible to admins.

## Set it up

1. **Get an Analytics API key.** Only the primary owner of the Claude
   Enterprise organization can enable API access and create one, in claude.ai
   under Organization settings, API. The key needs the `read:analytics`
   scope.
2. **Connect it in the data sources page.** In `/admin/data-sources` choose
   **Add source**, then **Claude Enterprise**. Paste the key and save: the
   key goes into the vault, is never shown again, and is tested right away.
   Under Advanced, the days the first pull reads (default 30) and the
   trailing days re-pulled on each run (default 2) can be changed.
3. **Create the data package.** The last step registers both tables, adds the
   row rule described below, puts them in a data package named "Claude
   Enterprise usage" and starts the first sync. After that, the tables
   sync once a day at 05:00 UTC.
4. **Share the package.** The package is ready but nobody has it yet. In
   [Data packages](/admin/data-packages), share it with the people or groups
   who should see their usage.

## Each person sees their own rows

The tables hold one row per person, so the setup above puts a row rule on each
of them: a person reads only the rows whose email is their own, and admins
read every row. If row rules are switched off on your instance, the setup
switches them on. Usage that Anthropic cannot attribute to a person has no
email and is only visible to admins.

The tables are kept on the server and are never downloaded with `agnes pull`,
which is what lets the rule apply. Emails are stored in lower case. If your
identity provider uses a different address than the one on the Claude seat, a
person's rows will not match their account.

Admins read every row only with an everyday sign-in or a token minted without
a surface. A token from `agnes init` is filtered like an ordinary person's.

To do the same from the command line, repeat for each table:

```bash
agnes admin connection add --name claude-enterprise --source-type claude_enterprise --config '{}' --default
agnes admin connection secret <connection-id>
agnes admin register-table claude_enterprise_usage_daily --source-type claude_enterprise \
  --query-mode materialized --source-table usage_daily --server-only --sync-schedule "daily 05:00"
echo 'SELECT * FROM claude_enterprise_usage_daily WHERE email = lower($user_email)' > usage.sql
agnes admin update-table claude_enterprise_usage_daily --policy @usage.sql \
  --policy-note "Each person reads only their own rows"
agnes admin data-package create --name "Claude Enterprise usage" --slug claude-enterprise-usage
agnes admin data-package add-table claude-enterprise-usage claude_enterprise_usage_daily
```

Use `engagement_daily` and `claude_enterprise_engagement_daily` for the second
table, and turn row rules on first under **Table access policies** in
`/admin/server-config` if they are off.

## Where people see it

Anyone who can read a table sees it on the [Activity center](/me/activity), in
the period picked there:

- **Claude Enterprise (seat)**: tokens and requests by product, from
  `claude_enterprise_usage_daily`. Only usage attributed to a person counts;
  service account usage and unattributed usage are left out.
- **Claude Enterprise (seat) activity**: message, session, commit and pull
  request counts and Claude Code lines of code added and removed, from
  `claude_enterprise_engagement_daily`.

The sections show the rows the table grant and the row rule allow, added up
without names. With the row rule from the setup above a person sees their own
seat. Without it, everyone who has the package sees the totals of everyone. The
heading says how many people the numbers cover.

When the leaderboard is on (`activity_leaderboard`) and a person can read more
than their own row, two more sections follow the leaderboard:

- **Claude Enterprise (seat) leaderboard**: the top 10 seat users by tokens
  outside Claude Code in the period, then requests, then active days, with
  their name, team, requests, Claude Code tokens for reference and active days,
  plus the reader's own row when they are not in the top 10. A seat user with
  an Agnes account shows under their Agnes name and team; one without shows
  as "Seat user without an Agnes account", with no name.
- **Claude Enterprise (seat) by team**: each team's tokens outside Claude Code
  and requests, and how many seat users it has. Teams are the same as on the
  leaderboard, and teams under five people are pooled into Other. A seat user
  without an Agnes account is in no team, so the team totals can add up to less
  than the section total.

The main leaderboard counts the same seat usage. When the reader may read more
than their own seat row, each person's tokens outside Claude Code from the seat
data are added to the tokens that rank them (Claude Code is already in their
session telemetry, so it is not added twice, and neither is Cowork while Cowork
session telemetry is on), and a seat user with no session
telemetry ranks too. A person with seat data carries a "Claude Enterprise"
badge, and an "Of which Claude Enterprise" column shows their seat tokens. Team
totals include it. Active days are the larger of the telemetry days and the seat
days, so they are a lower bound for someone with both. Seat users without an
Agnes account are not on the main leaderboard.

With the row rule from the setup above, everyone sees only their own seat and
these two sections stay hidden, and the main leaderboard counts session
telemetry only. Without it, everyone who has the package sees
everyone's names and figures. They stay hidden too when a row rule hides token
or request figures, and in a period in which no seat used anything outside
Claude Code.

A section is left out while its table has not synced, or when a row rule
removes a column the section needs, such as `email`. A rule that removes a
lines of code column keeps the section.

Claude Code appears for reference and is left out of the section's token total.
The sections show the last successful sync of each table and which days the data
covers. A figure the row rule hides or replaces with text shows as
**Not available**.

## Claude Code is counted twice if you add the two sources

Claude Code sessions that report through OpenTelemetry already appear in
`agnes_turns`. The usage table also carries Claude Code under the
`claude_code` product. Use one source for Claude Code when you add figures
together, and use this table for the other products.
