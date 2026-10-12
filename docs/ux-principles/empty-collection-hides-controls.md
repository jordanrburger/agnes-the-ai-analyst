# empty-collection-hides-controls

**Status:** proposed

**Rule:** A collection with no records at all shows only its empty state — what the collection holds and how to add the first record — with no search, filter, sort or display controls; when search or filters leave nothing, the controls stay so the person can widen them.

**Applies to:** record collections: index pages, sections of them, related-record tables. The page head and its actions (the title, the primary "New" action) stay in both states. A collection is empty only when its query returns no records with nothing narrowing it; a server-side search or an active filter that returns nothing is a "nothing found" state, so its controls stay.

**Not for:** option pickers and dialogs, whose choices are not a collection the person owns; editorial or prose lists.

**Why:** On `/semantic-layer`, flipped in PR #4142, the React page hid search and sort on an empty list while the Jinja page showed them. A search box over nothing has nothing to find, and controls around an empty list hide the one thing the person can do next, which is add the first record. https://github.com/keboola/agnes-the-ai-analyst/pull/4142

**Enforcement:**

- spa: `IndexPage` and `IndexSection` derive the state from the query: no records gives `empty`, which replaces the toolbar and body with the `empty` slot, and a search or filter that leaves no rows gives `nothing_found`, which keeps the toolbar. A page cannot render its toolbar over an empty collection. Tests: `web/src/patterns/IndexSection.test.tsx`, `web/src/patterns/IndexPage.test.tsx`.
- jinja: review only. When a Jinja list is touched, render its toolbar only when the list has records.

**Known gaps:**

- `app/web/templates/semantic_layer_list.html` renders its toolbar on an empty list; it is the legacy twin of a flipped page and goes away with its template.
