# list-quick-filter

**Status:** accepted

**Rule:** A collection a person scans for a record, or an option list they pick from, offers a quick filter once it can hold more than 6 items; the filter ignores case and diacritics and every whitespace-separated term must match.

**Applies to:** record collections (index tables and cards, sections of them, related-record tables) and option pickers (facet filters, multi-select and checkbox pickers in dialogs, selects with open-ended options). A server-paginated or partially loaded collection must search the whole collection on the server; filtering only the loaded rows is not compliant, because it reports "no match" while matches exist unloaded.

**Not for:** navigation menus, row-action menus, editorial or prose lists, lists bounded at 6 or fewer by construction, and the Sources list under a chat answer (`ChatSourceList` in `ChatFootHover`): it holds one answer's sources, opens on hover, and is rarely long, so a field inside a hover list would cost more than it saves. The same holds for the found-documents block under a chat answer (`DocumentResults`): it holds one search's top hits, and asking Agnes a narrower question is the filter.

**Why:** PR #3700 added a quick filter to one picker as a one-off while about 20 of 33 index pages had no search and the 12 that did each wrote their own matching. https://github.com/keboola/agnes-the-ai-analyst/pull/3700

**Enforcement:**

- spa: `IndexPage` and `IndexSection` own the matching (`web/src/patterns/quickFilter.ts`), so a page supplies `searchText` and cannot get case, accents or multi-word wrong. Tests: `web/src/patterns/quickFilter.test.ts`, `web/src/patterns/IndexPage.test.tsx`, `web/src/patterns/IndexSection.test.tsx`, `web/src/patterns/FacetFilter.test.tsx`. Guard: `web/src/patterns/ux-list-quick-filter.test.ts` fails an `IndexPage` or `IndexSection` without `search` unless its file is in `web/ux-exemptions.json`, and the number of `debt` entries there only goes down.
- jinja: review only. When a Jinja list is touched, follow the approach of PR #3700 in `app/web/templates/admin_users.html`.

**Known gaps:**

- `EditableRows` choice columns (`web/src/patterns/EditableRows.tsx`); a long option list belongs in a `select` column, which filters.
- The direct `Combobox` in `web/src/features/artifacts-filters/ArtifactSharing.tsx`.
- `CollapsibleList`: showing 5 items does not bound a collection.
- Cursor-paginated `/notifications` needs a server-side search.
- Every `debt` entry in `web/ux-exemptions.json`.
