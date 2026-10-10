### Internal
- **`CollapsibleList` folds a long list behind "Show N more" and opens an item
  from its one-line summary to its detail.** A new React page pattern for what
  `<details>` would do in HTML, which the `ProseView` pattern cannot express:
  the first few items show, a button reveals the rest and moves focus to the
  first revealed one, and each item with a detail opens from a disclosure
  button built on the design system's `Collapsible`.
