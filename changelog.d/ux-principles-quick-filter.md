### Changed

- Searching a list in the web app now ignores case and accents and requires every word you type to match, so "sdilenych skupin" finds "Skupina sdílených dat". The same matching applies across the admin, wallet and agent lists.
- The option search inside a filter menu appears from 7 options instead of 11.
- The semantic sources page (`/admin/semantic-sources`) and the design systems page (`/artifacts/design-systems`) gain a filter box.

### Internal

- UX principles registry: user-facing rules live in `docs/ux-principles/`, are indexed for agents in `.claude/rules/ux-principles.md`, and are checked by `tests/test_ux_principles.py`. The first principle, `list-quick-filter`, is enforced by the shared `IndexPage`/`IndexSection` patterns (which now own list matching through `searchText`) and a vitest guard with a shrink-only exemption list in `web/ux-exemptions.json`.
