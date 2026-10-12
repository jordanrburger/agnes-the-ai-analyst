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
