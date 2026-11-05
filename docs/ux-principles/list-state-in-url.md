# list-state-in-url

**Status:** proposed

**Rule:** A list's search, filters, view and ordering live in the page address, so reloading, going Back or opening a copied link returns a person to the same list.

**Applies to:** every page whose body is a list a person narrows: index pages, sections of records on a detail page, admin lists, split-view lists.

**Not for:** a picker or search inside a dialog, side panel or popover that closes when the choice is made (its state ends with it), a composer, and Jinja pages.

**Why:** Decision D22 says a list's state (view, search, filters, ordering) lives in the URL, but on 2026-11-05 80 page lists in 70 files kept their search term in component state: a reload, a Back press or a link sent to a colleague dropped it, while the neighbouring lists kept theirs. `features/improvement/listState.ts` (`useListState`) already does it right for the Improvement pages. TEAG-1453.

**Enforcement:**

- spa: the route owns the state through its search params (`validateSearch` plus `navigate({ search, replace: true })`). Guard: `web/src/patterns/ux-list-state-in-url.test.ts` fails, in routes and features, a list `search` whose `onChange` writes a `useState` setter, and a search control (`ListSearch`, `SearchInput`) or a setter named for a search (`setTerm`, `setQuery`, `setSearch`) fed by `useState`, unless the file is a `debt` entry in `web/ux-exemptions.json` whose `count` covers it, `not-a-page` (a search inside a picker, dialog, popover or side panel) or `url-backed` (a debounced draft whose committed value goes to the URL); the total debt only goes down.
- jinja: review only.

**Known gaps:**

- 70 files with 80 lists are `debt`. Each moves to the URL with one shared hook; promoting `useListState` from `features/improvement` into `web/src/patterns` needs the frontend lead's approval (D47) and comes first.
- Filters, view tabs and ordering held in component state are not detected yet; only the search term is.
- A search inside a dialog or panel is exempted by hand as `not-a-page`; a file that holds both a page search and a dialog search (the Pages section and its page-history dialog) counts both, because exemptions are per file. The guard counts findings per file, so a new search that replaces an old one in a listed file keeps the count and passes.
