### Fixed
- **A skill or plugin an agent already has shows as enabled when you add skills,
  and turning it off removes it.** An agent set up with `agnes agent scope set`
  keeps the id the Library shows, while the list of skills and plugins used the
  marketplace's prefixed id, so the agent panel's **Add a skill or plugin** dialog
  offered **Enable** for an item the agent already had, Enable saved the same item
  a second time under the other id, and turning it off left the agent with it. The
  dialog, the agent builder's Tools section and its schedule form now treat both
  ids as the same item.
