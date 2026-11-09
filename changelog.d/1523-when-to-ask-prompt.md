### Added
- **The chat agent asks fewer, better-shaped questions, behind the `quick_choices` switch.** With it on, the shipped
  workspace prompt gains a "When to ask, and how to offer choices" section: ask only when the reading changes the
  result and otherwise state the assumption, offer at most three options with a description each and the best one
  first, and keep a plan to five steps with a time estimate and what the person gets. A saved workspace prompt is
  unaffected.
