### Changed
- **Slack answers show charts as pictures and tables as searchable data
  tables.** With `slack_rich_replies` on, a chart in an answer is drawn as an
  image (ranking bars, trend line or area, share ring) and the first table is
  a Slack data table with clickable links, green and red chips for signed
  changes and tags for short repeated values. The card holds only the final
  answer, not what the agent wrote between tool calls. Chart images need the
  `files:write` scope, now in the Slack app manifest; an existing app without
  it keeps Slack's own charts until it is reinstalled with the new manifest.
