# dates

**Status:** proposed

**Rule:** A point in time is shown relative ("5 minutes ago", "3 days ago") when it is less than 7 days old and as an absolute date in the viewer's locale and time zone otherwise, always with the local date and time to the minute, its zone named (an abbreviation or a UTC offset, as the locale gives it), and the UTC time beside it on hover (left out when the viewer's offset from UTC is zero at that moment); every absolute date uses the one format.

**Applies to:** every point in time a person reads in the UI: when a record was created, updated, synced, approved or last run, in tables, cards, page-head facts, detail sections, panels and history lists. A calendar date with no time of day (a day bucket in a chart, a due date) uses the same absolute format without the time.

**Not for:** durations and countdowns ("runs every 6 hours", "expires in 2 days"), date ranges picked in a filter (`TimeRange`, `DateRangeFilter`), machine-readable values a person copies (an ISO string in a code block, an API reference), and charts' axis ticks.

**Why:** Pages formatted dates themselves: `toLocaleString` in some, a hand-written `6 Oct 2026, 14:05` in others, "Today" in one panel, "N days ago" in another, an Ago column next to an absolute one, and US-only `en-US` dates on a few. The same moment read differently on two pages, and a reader could not tell a server time in UTC from a local one. https://github.com/keboola/agnes-the-ai-analyst/issues/4125. The first tooltip showed the full local time with seconds and no zone name, then the same moment in UTC with seconds, so a reader saw two unlabelled times for one moment; it now names the local zone and drops the seconds.

**Enforcement:**

- spa: the `Timestamp` pattern (and `formatTimestamp` / `formatAbsolute` / `formatExact` from `web/src/patterns/timeFormat.ts` where a string is needed) implements the rule: relative under 7 days, `Intl` `dateStyle: 'medium'` + `timeStyle: 'short'` in the viewer's locale and zone otherwise, a zone-less server time read as UTC, and in the tooltip one line: the local weekday, date and time to the minute with `timeZoneName: 'short'` (an abbreviation such as CEST or PDT, or an offset such as GMT+2 where the locale has no abbreviation for the zone), then the UTC time in brackets (with the UTC day when it differs from the local one), the brackets left out when the viewer's offset from UTC is zero at that moment (UTC itself, and zones such as Europe/London in winter, whose local half then reads GMT). The guard `web/src/patterns/ux-dates.test.ts` fails a route or feature file that formats a date itself (`toLocaleDateString`, `toLocaleTimeString`, `toLocaleString` on a date, `Intl.DateTimeFormat`, `Intl.RelativeTimeFormat`, or a local `formatDate`/`timeAgo`-style helper), with exemptions in `web/ux-exemptions.json` under `dates`.
- jinja: review only. A Jinja page that shows a time keeps its current filter until the page is ported to React.

**Known gaps:**

- Jinja templates and `app/web/router.py` / `app/web/admin_signals.py` format dates with `strftime` and their own relative filters; they follow the rule only once their page is React.
- The guard recognises local helpers by name; a helper with an unusual name that formats a date by hand escapes it and is caught in review.
- The macOS app builds its own tooltip (`ConversationTimeFormatting.exactTooltip`, vocabulary key `common.time_exact`) with seconds on both times and no zone name on the local one; it still shows the earlier shape.
