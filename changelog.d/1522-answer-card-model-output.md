### Added
- **Chat answers can declare an answer card, behind the `answer_card` switch.** With it on, the shipped workspace prompt
  gains an "Answer card" section: an answer with one headline number says it in the first sentence and declares it in its
  `sources` block as `kpi`, `period`, `compare` and `filter` lines. The chat returns the parsed card as `sources.card` on
  the live answer and on history reads; the web chat does not draw it yet. Off: no section and no `card`. Turn it on in
  the admin server config (`features.answer_card: true`).
