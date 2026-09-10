### Changed
- **A suggested question now prefills the composer instead of sending itself.**
  Clicking one used to submit immediately, so the reader never saw the text,
  could not edit it, and paid a sandbox spawn plus a model turn for a question
  they had not written. Prefilled, the card is a first draft — click "What was
  net revenue retention last quarter?", change "quarter" to "month", send. That
  editability is the whole value of a starter and sending removed it. One
  shared helper (`fillComposer`) with the `/chat?q=…` deep link, which already
  worked this way because a GET must stay side-effect free.
- **The generic starter cards are gone, and what replaces them is authored per
  deployment.** "Summarize a document", "Find an owner or expert", "Explain a
  metric or term" and "Compare revenue trends" were CATEGORIES, and a category
  cannot be answered — only narrowed — which is why all four of their openers
  began *"Ask me which…"*: a click bought an interview, not an answer. They
  were also identical on every instance, so some of them named data a given
  deployment does not have. The plain chat now offers the `example_questions`
  an admin wrote on each data package, filtered to the packages that caller can
  reach and taken round-robin so four slots show four datasets rather than one.
  Every question is answerable as typed, and none can reference data the reader
  cannot see, because the package it came from is in their accessible set by
  construction. Falls back to the metric catalog ("How is finance/arr defined
  here?") when no reachable package has authored questions, and to nothing at
  all when neither exists — an empty slot beats four questions the instance
  cannot answer, which is the standard the zero-data sets already hold.
- The one surviving admin question is phrased as a question. Its opener was a
  46-word instruction aimed at the model, ending in *"Check the real state
  rather than guessing, and tell me plainly if you cannot read some of it"* —
  invisible while the card auto-sent, unreadable once it lands in the input,
  and a poor thing to tell a reader in their own words.

### Fixed
- The suggestion row is sticky against unrelated repaints. Two callers repaint
  it without knowing anything about agents — boot, and the sidebar load — and
  either one landing after the hero resolved wiped the selected agent's
  questions back to the generic set.
