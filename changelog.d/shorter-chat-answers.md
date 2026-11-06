### Added
- **Shorter chat answers, behind the `short_answers` switch.** With it on, the
  default chat agent leads with the answer, keeps it to about 120 words unless
  you ask for detail, and drops process narration, repeated table contents and
  closing summaries. Agents with their own instructions are unchanged. In the
  comparison run the median answer went from 127 to 58 words with no loss in
  correctness. Turn it on in the admin server config.
