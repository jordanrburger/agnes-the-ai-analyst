### Internal
- Extracted the `IndexPage` archetype (`PageHeader`, `StateView`,
  `ConfirmAction`, `IndexBody`, `IndexPage`) into `web/src/patterns/`, added a
  static archetype guard (`web/src/patterns/archetype-guard.test.ts`) that
  fails a route whose root is not a composed archetype, and recomposed the
  `/admin/knowledge-digests` React pilot from it.
- Added `.claude/rules/frontend-patterns.md` and ESLint rules
  (`no-restricted-imports` for `@keboola/design` under `src/routes/**`,
  `no-restricted-syntax` banning `dangerouslySetInnerHTML` under
  `src/routes/**`, `src/patterns/**`, `src/features/**`) that steer new pages
  toward composing an archetype instead of hand-built layout.

### Fixed
- The `/admin/knowledge-digests` subtitle shows the delivered file name in
  full (`.claude/rules/ka_<slug>.md`); the browser used to swallow `<slug>` as
  an unknown HTML tag and print `ka_.md`.
