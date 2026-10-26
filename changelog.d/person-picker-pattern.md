### Internal
- **One people picker.** Owner fields (metrics, certified queries, agent transfer)
  use the shared `PersonPicker` pattern, which also marks people who are already
  taken and can offer an invite; search results refresh when the window regains
  focus and a failed search is retried when the list is reopened.
