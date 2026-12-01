### Changed
- **Agents now take the obvious next step and offer one more.** Every agent,
  including the default one, does the extra read or check a request clearly
  needs instead of asking first, mentions what the person would want to know
  but did not ask about, and, when a concrete next action follows from the
  result, ends its answer with a one-line offer to do it ("Want me to send this
  to #sales every Monday?"). What an agent checks with the person before a
  write, a send or a delete is unchanged. The rule lives in the shared "How to
  talk" rules (`src/how_to_talk.py`), so it also reaches Slack, Teams and the
  agent API, where the follow-up buttons of the web chat do not show.
