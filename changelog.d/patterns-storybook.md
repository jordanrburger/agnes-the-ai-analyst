### Internal
- **The React page patterns now have a Storybook.** Every module in
  `web/src/patterns/` has a story (`pnpm --dir web storybook`), a Vitest guard
  fails `pnpm check` when a new pattern ships without one, CI builds the
  Storybook on every pull request, and `main` deploys it as a static site to
  Vercel once the deploy credentials are set (`docs/frontend-spa.md` →
  *Patterns Storybook*). Development tooling only; nothing reaches the image.
