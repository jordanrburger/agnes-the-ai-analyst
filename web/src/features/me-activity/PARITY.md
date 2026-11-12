# /me/activity feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja head
(`me_activity.html`, removed in dd46606cdb). Applies decision D10 and is tracked in
keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] Method footnote "An active day is a calendar day with at least one session. Dates are in UTC …" — `.act-method` (React: the overview section's subtitle, `overviewMeta`, also while the period updates; it scopes UTC to the day counts and charts, since the record rows show times in the reader's zone per D28; audit row U17)
