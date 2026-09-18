### Changed
- **`/me/issues` and `/admin/issues` now name a report by its support-tracker
  key and show the tracker's category.** The identifier column carries
  `external_key` once the outbound send has landed, and falls back to `#42`
  until then, so nothing on the row implies a ticket exists while the report
  is still in the outbound queue. The old **Kind** column is now
  **Category** and renders `external_category` (the classification triage
  applied); a row that has not been pushed since the tracker started sending
  one renders nothing rather than a default.

### Removed
- **The kind picker is gone from every input surface** — the four radios in
  the "Report a problem" dialog, `agnes issue report --kind`, and the `kind`
  argument of the `report_issue` MCP tool on both servers. Reporters picked
  it unreliably; the classification that counts is the one applied during
  triage in the support tracker. `POST /api/issues` still accepts `kind` and
  the column is unchanged (`NOT NULL`, default `bug`), so the API stays
  backward compatible and programmatic callers can still set it.
