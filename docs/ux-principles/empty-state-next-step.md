# empty-state-next-step

**Status:** proposed

**Rule:** An empty collection says why it is empty and what to do next: "nothing here yet" offers the page's primary action (or explains who creates the records), "nothing matches" offers clearing the search and filters.

**Applies to:** record collections: index pages, sections of them, related-record tables, in both empty states. "Nothing here yet" is a query that returns no records with nothing narrowing it; "nothing matches" is a search or filter that leaves no rows.

**Not for:** option pickers and dialogs; a collection the person cannot add to and nobody they can reach creates (a read-only audit log) still says why it is empty, but has no action to offer.

**Why:** An empty list that only says "No packages" leaves the person guessing whether something failed, whether they lack access, or how to get the first record; a "no matches" with no way back makes them hunt for the search box and every applied filter. https://github.com/keboola/agnes-the-ai-analyst/issues/4128

**Enforcement:**

- spa: the patterns own both states. `IndexPage` renders its primary action inside the "nothing here yet" state (a page can pass its own `emptyAction`), and `IndexPage` and `IndexSection` render "Clear search and filters" inside the "nothing matches" state, which resets the search, the Filter menu and the page's own filter (`filter.clear`). A section's `nothingFound` is plain text, so a page cannot replace the clear action with its own markup; extra actions go in `nothingFoundActions` beside it. Tests: `web/src/patterns/IndexSection.test.tsx`, `web/src/patterns/IndexPage.test.tsx`.
- spa, "explains who creates the records": review only. The page's `empty` copy says it when there is no primary action.
- jinja: review only. When a Jinja list is touched, its empty state gets the page's primary action and its "no matches" state a link that clears the search and filters.

**Known gaps:**

- Sections that share one toolbar (`IndexPage` with `shared`) render "nothing matches" without the clear action, because the shared state has no setters in the section; the shared toolbar's own "Clear all" remains.
- Empty states built by feature panels outside `IndexPage`/`IndexSection` (the agent requests list, the wallet panels) keep their own markup and are reviewed by hand until they move onto the patterns.
