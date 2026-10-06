### Internal
- **The React page patterns now have a Storybook.** Every module in
  `web/src/patterns/` has a story (`pnpm --dir web storybook`), a Vitest guard
  fails `pnpm check` when a new pattern ships without one, CI builds the
  Storybook on every pull request, and `main` deploys it as a static site to
  Vercel once the deploy credentials are set (`docs/frontend-spa.md` →
  *Patterns Storybook*). Development tooling only; nothing reaches the image.

### Changed
- **React list and detail pages read more cleanly.** A list can mark its
  record-name links (`index-page__name`) to show them in the primary colour,
  row cells are vertically centred, every
  enabled button shows a pointer cursor, a detail page's header has more space
  between the back link, eyebrow, title and description and a rule under it,
  and the action in an empty, missing or failed state is one plain button
  instead of a button inside a bordered box.
