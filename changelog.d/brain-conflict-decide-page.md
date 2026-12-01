### Changed
- **Settling a contradiction in the Brain is one clear choice.** The decide page of a
  decision request that comes from a contradiction asks "Which is right about
  <subject>?" and shows the two statements side by side (stacked on a phone): **In
  the Brain now**, with who taught it, when it last changed and a link to its Brain
  page, and the new one, with who said it and when. A person picks one and confirms,
  with an optional "Why". Title, Answer with, Review by and the decider field are
  gone for these requests; the server titles the decision with the subject. The
  request, its readings and the in-chat decision card say "In the Brain now" and "New
  statement" instead of "corporate memory", also for requests filed before. The API
  stays compatible: `title` is optional with `memory_conflict_choice`, and the request
  detail gains a `conflict` block with both sides.
