### Added
- **What the Brain learned.** A page in the Brain Space tells the Brain's week as a story: what Agnes learned,
  corrected and dropped and from how many people, with a two-week chart; what people are trying to settle,
  most people first (contradictions side by side, and for admins the open questions asked by the most people);
  what was settled this week; which Brain pages grew and who taught them; and every change with its reason,
  what it used to say, the Brain page and who it came from. People who may retire memory can undo a learned or
  corrected fact, and admins also see what Agnes refused. Behind the new `brain_learned_page` switch (off by
  default, needs Brain pages). See [Brain](/documentation/brain).
- **Brain autopilot settles by agreement and closes answered questions.** One fact can have several competing
  versions; when more people independently say one version than stood behind the stored fact (at least two,
  and more than any other version), Agnes applies it and closes the others, unless a person already settled
  that fact. Agnes also closes an open knowledge question once a stored fact answers it, checking only the few
  questions worded like the fact.
- **Retire only the wording you saw.** `POST /api/memory/items/{item_id}/retire` and `agnes admin memory items
  retire --expected-revision` take an optional revision and answer `409 item_changed` when the fact changed since,
  so Undo on What the Brain learned never removes a newer correction.
