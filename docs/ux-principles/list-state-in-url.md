# list-state-in-url

**Status:** proposed

**Rule:** A list's search, filters, view and ordering live in the page address, so reloading, going Back or opening a copied link returns a person to the same list.

**Applies to:** every page whose body is a list a person narrows: index pages, sections of records on a detail page, admin lists, split-view lists.

**Not for:** a picker or search inside a dialog, side panel or popover that closes when the choice is made (its state ends with it), a composer, and Jinja pages.

**Why:** Decision D22 says a list's state (view, search, filters, ordering) lives in the URL, but on 2026-11-05 81 page lists in 71 files kept their search term in component state: a reload, a Back press or a link sent to a colleague dropped it, while the neighbouring lists kept theirs. The Improvement pages already did it right with `useListState`, which now lives in `web/src/patterns/listState.ts`. TEAG-1453.

**Enforcement:**

- spa: a list's search term comes from `useUrlSearchTerm()` in `web/src/patterns/listState.ts`: it keeps `?q=` in the address on any route, debounced, replacing the history entry. A route that also keeps filters in the URL uses `useListState(search, update)` from the same file with its own `validateSearch` (`listSearch`). Never a `useState` for the term and never a hand-written debounce to the URL. Guard: `web/src/patterns/ux-list-state-in-url.test.ts` fails, in routes and features, a list `search` whose `onChange` writes a `useState` setter, and a search control (`ListSearch`, `SearchInput`) or a setter named for a search (`setTerm`, `setQuery`, `setSearch`) fed by `useState`, unless the file is a `debt` entry in `web/ux-exemptions.json` whose `count` covers it, `not-a-page` (a search inside a picker, dialog, popover or side panel) or `url-backed` (a debounced draft whose committed value goes to the URL); the total debt only goes down.
- jinja: review only.

**Known gaps:**

- 68 lists are `debt`. The first 13 route lists moved to `useUrlSearchTerm` on 2026-11-05 (the frontend lead approved the shared hook); five of them already kept the term in the URL with a hand-written debounce, now replaced by the hook.
- Filters, view tabs and ordering held in component state are not detected yet; only the search term is.
- A search inside a dialog or panel is exempted by hand as `not-a-page`; a file that holds both a page search and a dialog search (the Pages section and its page-history dialog) counts both, because exemptions are per file. The guard counts findings per file, so a new search that replaces an old one in a listed file keeps the count and passes.
