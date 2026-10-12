---
paths: ["web/**", "app/web/**"]
---

# UX principles

Every UI change honours every accepted principle below. Read the entry for the
one your change touches: it names the surfaces it applies to and how each is
enforced. A page that must be exempt goes into `web/ux-exemptions.json` with a
reason, never silently. To add, change or retire a principle use the
`agnes-ux-principles` skill.

- [list-quick-filter](../../docs/ux-principles/list-quick-filter.md) — A collection a person scans for a record, or an option list they pick from, offers a quick filter once it can hold more than 6 items; the filter ignores case and diacritics and every whitespace-separated term must match.
- [empty-collection-hides-controls](../../docs/ux-principles/empty-collection-hides-controls.md) — A collection with no records at all shows only its empty state — what the collection holds and how to add the first record — with no search, filter, sort or display controls; when search or filters leave nothing, the controls stay so the person can widen them.
