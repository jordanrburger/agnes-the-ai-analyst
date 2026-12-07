# list-quick-filter

**Status:** accepted

**Rule:** A collection a person scans for a record, or an option list they pick from, offers a quick filter once it can hold more than 6 items; the filter ignores case and diacritics and every whitespace-separated term must match.

**Applies to:** record collections (index tables and cards, sections of them, related-record tables) and option pickers (facet filters, multi-select and checkbox pickers in dialogs, selects with open-ended options). A server-paginated or partially loaded collection must search the whole collection on the server; filtering only the loaded rows is not compliant, because it reports "no match" while matches exist unloaded.

**Not for:** navigation menus, row-action menus, editorial or prose lists, lists bounded at 6 or fewer by construction, and the Sources list under a chat answer (`ChatSourceList` in `ChatFootHover`): it holds one answer's sources, opens on hover, and is rarely long, so a field inside a hover list would cost more than it saves. The same holds for the found-documents block under a chat answer (`DocumentResults`): it holds one search's top hits, and asking Agnes a narrower question is the filter.

**Why:** PR #3700 added a quick filter to one picker as a one-off while about 20 of 33 index pages had no search and the 12 that did each wrote their own matching. https://github.com/keboola/agnes-the-ai-analyst/pull/3700

**Enforcement:**

- spa: `IndexPage` and `IndexSection` own the matching (`web/src/patterns/quickFilter.ts`), so a page supplies `searchText` and cannot get case, accents or multi-word wrong. Tests: `web/src/patterns/quickFilter.test.ts`, `web/src/patterns/IndexPage.test.tsx`, `web/src/patterns/IndexSection.test.tsx`, `web/src/patterns/FacetFilter.test.tsx`. `ActivityList`, `CollapsibleList` and `LandingList` take a required `search` declaration, so a list without one does not compile: `text` (the words of each row; the pattern filters in the browser), `onSearch` (the list's query searches the whole collection on the server), `bounded` (why it never holds more than 6), `elsewhere` (which search on the page covers the whole collection) or `debt` (why it has no search yet). The field shows once a searchable list holds more than 6 items, and a list of 6 or fewer renders exactly as before. Guard: `web/src/patterns/ux-list-quick-filter.test.ts` fails an `IndexPage` or `IndexSection` without `search`, any of the three with a `debt` declaration, and a `text` declaration in a file that loads its list page by page, unless the file is in `web/ux-exemptions.json`; the number of `debt` declarations and entries only goes down. `web/src/patterns/hand-written-matcher-guard.test.ts` fails a new `toLowerCase().includes(` in `web/src/features` or `web/src/routes`, and its baseline only shrinks.
- jinja: review only. When a Jinja list is touched, follow the approach of PR #3700 in `app/web/templates/admin_users.html`.

**Known gaps:**

- `EditableRows` choice columns (`web/src/patterns/EditableRows.tsx`); a long option list belongs in a `select` column, which filters.
- The direct `Combobox` in `web/src/features/artifacts-filters/ArtifactSharing.tsx`.
- Cursor-paginated `/notifications` needs a server-side search.
- Every `debt` entry in `web/ux-exemptions.json`, including the lists whose endpoint has no search or that page or cap their rows before filtering.
- A list rendered by hand, outside the patterns above, is caught only in review.
