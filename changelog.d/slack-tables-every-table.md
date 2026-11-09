### Changed
- **Every table in a Slack answer is a searchable data table.** With
  `slack_rich_replies` on, a second or third table no longer falls back to
  aligned text that wraps on a narrow screen; tables share Slack's per-message
  size budget and only fall back once it is used up. A change column (headed
  Change, Δ, QoQ, YoY, vs and the like, or one where every value carries a sign)
  shows green and red chips for amounts too, not only percentages. A table
  without a heading or a "…:" lead-in gets no caption instead of its column
  names, and a long lead-in is shortened to its first clause.
