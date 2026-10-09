# Patterns Storybook — design

Date: 2026-10-06
Status: implemented in PR A (steps 2 and 3 pending)

## Goal

Make the React page patterns in `web/src/patterns/` visible to Agnes
developers and agents, and also to designers and PMs, on a hosted page that
needs no checkout and no running instance. Reusing the patterns in other
Keboola applications is out of scope.

Success:

- Every pattern module in `web/src/patterns/` has a story, and CI fails when a
  new module ships without one. This turns the existing rule in
  `.claude/rules/frontend-patterns.md` ("with its own story and its own test")
  from prose into a guard.
- A public URL serves the current `main` patterns, rebuilt on every change to
  `web/`.
- Optionally, the patterns appear in the sidebar of the `@keboola/design`
  Storybook (design-keboola.vercel.app) through Storybook composition.

## Why not a `@keboola/design/patterns` export

The patterns are coupled to Agnes: `ApiError` from `web/src/api/errors`,
`useBlocker` from TanStack Router (`FormPage`), and roughly 900 lines of
`patterns.css` written against the legacy Agnes `--ds-*` tokens, which are not
the design system's tokens. They also change in most SPA-wave pull requests.
Moving them into the design-system package would mean decoupling all of that
first and then paying a design-system release plus a version bump in Agnes for
every pattern change. Nothing else consumes them today, so that cost buys
nothing. The design system's Storybook *infrastructure* is reused as
configuration (same Storybook major, same addons, same Vercel deploy shape),
not as a package.

## Architecture

Everything is built and deployed from this repository. The `keboola/ui`
repository receives only one optional configuration line (step 4).

```
web/src/patterns/*.stories.tsx
        │  pnpm build-storybook  (Agnes CI, push to main touching web/)
        ▼
web/storybook-static/  ──vercel deploy (static dir)──▶  agnes-patterns.vercel.app
                                                            ▲
                     optional: design-keboola.vercel.app ───┘
                     (`refs` in keboola/ui loads index.json + iframes at runtime)
```

### 1. Storybook in `web/`

- Storybook 10 with `@storybook/react-vite`, on the same minor
  `keboola/ui` pins for `packages/design` (10.6.x at the time of writing).
  Addons: `@storybook/addon-docs` (autodocs) and `@storybook/addon-a11y`. No
  `addon-vitest` story tests in this change.
- Dev dependencies go into `web/package.json`; the updated `pnpm-lock.yaml`
  is committed. The Docker `web` stage
  runs a full `pnpm install`, so its install grows. This affects build time
  only, not the runtime image, because the stage copies out only the
  `vite build` output. Playwright is already a dev dependency installed there,
  so this is not a new kind of cost. The PR records the before/after duration
  of the `web` stage.
- `web/.storybook/main.ts`:
  - `stories: ['../src/**/*.stories.tsx']`
  - a dedicated `web/.storybook/vite.config.ts` (`builder.viteConfigPath`)
    that imports the design-token scoping plugin from `src/build-plugins/`
    rather than copying it, and does not inherit the app's base path, outDir
    or router plugin
  - `build.sourcemap = false`, so the public build exposes no readable source
  - telemetry and crash reports off, as in the design system
- `web/.storybook/preview.tsx`:
  - imports `src/styles.css` (compiled design-system CSS) and the legacy
    `--ds-*` token stylesheets the SPA shell loads (`spa_stylesheets` in the
    shell: `app/web/static/css/design-tokens.css` and the theme skins). The
    implementer takes the exact list from the shell rather than guessing it.
  - renders each story inside `<div id="agnes-spa">` plus the
    `data-agnes-spa-portal` element, so the scoped tokens and Radix portals
    resolve exactly as in the app
  - a `theme` toolbar global sets `data-theme` on `<html>`, with the values
    `paper` (default), `blue`, `navy` and `dark`
  - a global decorator provides a `QueryClientProvider` and a TanStack memory
    router, because `FormPage` calls `useBlocker`
  - no operator-brand toolbar: without a brand, the design system paints its
    default palette, as an unbranded instance does
- Scripts: `storybook` (dev server) and `build-storybook`.
- `tsconfig.json` and `eslint.config.js` include `.storybook/**`. Stories obey
  the same lint rules as `src/patterns/`, including no comments in code.
- `web/storybook-static/` goes into `.gitignore` and `.dockerignore`.
- The app's Vite build never imports a story, so nothing from Storybook
  reaches the SPA bundle or its 150 KB budget.

### 2. Stories and the coverage guard

- One `<Module>.stories.tsx` beside each pattern module, for every non-test
  PascalCase `.tsx` module in `web/src/patterns/`. Modules with several
  exports (`FacetFilter.tsx` exports `FacetFilter`, `ExclusiveFacetFilter`,
  `FacetChips`) cover all of them in one file. `FormPage` gets its story too,
  even though it is not in the barrel.
- Titles group the sidebar: `Archetypes/IndexPage`, `Archetypes/DetailPage`,
  `Archetypes/FormPage`, and `Patterns/<Name>` for the rest.
- Archetype stories cover the states the archetype renders: populated,
  loading, empty, error (through `StateView`), and the interaction states
  that change the layout (an open `SidePanel`, an open `ConfirmAction`
  dialog, a dirty `FormPage` section with a server field error). Smaller
  patterns get one default story plus autodocs.
- Fixture data lives in `web/src/patterns/fixtures/`. It is invented and
  generic (`example.com`, `Sales orders`, `Jane Doe`), never copied from an
  instance. The page is public, and the repository's rule on
  customer-specific content applies to it.
- Guard `web/src/patterns/stories-coverage.test.ts` (Vitest, already part of
  `pnpm check`): for every PascalCase `.tsx` module in `src/patterns/` that is
  not a test, a sibling `.stories.tsx` must exist. The failure message names
  the module and the rule.
- CI: the `web` job in `.github/workflows/ci.yml` runs `pnpm build-storybook`
  after `pnpm check`, so a story that no longer compiles against a changed
  pattern fails the pull request, not the deploy.

### 3. Hosting

- A new Vercel project in the Keboola team, `agnes-patterns`, with
  production domain `agnes-patterns.vercel.app`, public, and Git integration
  off (deploys come only from CI, like the design system's).
- Workflow `.github/workflows/storybook-deploy.yml`:
  - trigger: `push` to `main` touching `web/**`, the legacy stylesheets the
    preview imports (`app/web/static/style-custom.css`,
    `app/web/static/css/**`) or the workflow itself, plus
    `workflow_dispatch`
  - steps: checkout, setup-node 22, pnpm 11.9.0, `pnpm install
    --frozen-lockfile`, `pnpm build-storybook`, then `vercel deploy storybook-static --prod`
    (a plain static-directory deploy) with the Vercel CLI pinned to an exact
    version
  - actions pinned by SHA, as every workflow here is
  - `concurrency: storybook-deploy`, cancel-in-progress, so only the newest
    `main` lands
- `web/.storybook/public/vercel.json`, copied into `storybook-static/`
  through `staticDirs`, sets
  `Access-Control-Allow-Origin: *` on `/index.json` and `/iframe.html`, which
  composition needs. Everything on the page is static and public anyway.
- Credentials: repository secret `VERCEL_TOKEN`, plus variables
  `VERCEL_ORG_ID` and `VERCEL_STORYBOOK_PROJECT_ID`. These are CI deploy
  credentials, not instance configuration, so the runtime config rule (vault,
  `instance.yaml`) does not apply. Nothing in the image reads them.
- No PR previews in this change.
- Prerequisites a person does: create the Vercel project and add the three
  values to the repository. Until then, the workflow skips the deploy with a
  notice instead of failing, so step 1–2 can merge first.

### 4. Optional: composition into the design-system Storybook

A separate pull request in `keboola/ui`, opened only after the first
production deploy exists. It adds one entry to
`packages/design/.storybook/main.ts`:

```ts
refs: {
  agnes: { title: 'Agnes patterns', url: 'https://agnes-patterns.vercel.app' },
},
```

At runtime the design-system Storybook fetches Agnes's `index.json`, lists its
stories in its own sidebar, and renders each one in an iframe served from the
Agnes deploy. Nothing from Agnes is built or copied in `keboola/ui`, and a new
Agnes deploy shows up there with no change on that side. Skipping this step
loses only the shared sidebar. The standalone URL still works.

## On-prem parity and shipped content

The Storybook is development tooling. It is not part of the image, adds no
runtime dependency, and needs nothing on an on-prem instance. Fixtures are
generic, and no story names a customer, host or instance.

## Documentation

- `docs/frontend-spa.md`: a short section on running (`pnpm --dir web
  storybook`), the hosted URL, and the coverage guard.
- `.claude/rules/frontend-patterns.md`: the "own story" sentence points at the
  guard and the URL.
- `changelog.d/patterns-storybook.md` under `### Internal`.

## Delivery

1. PR A: Storybook setup, stories for every pattern, the coverage guard, the
   `build-storybook` step in CI, the deploy workflow (skips without
   credentials), and docs. Mergeable on its own.
2. Person: create the Vercel project and add the secret and variables. The
   next push to `main` touching `web/` (or a manual dispatch) deploys.
3. PR B in `keboola/ui` (optional): the `refs` entry.

## Out of scope

- Storybook interaction or visual tests (`addon-vitest`, screenshot
  baselines). The existing frontend gates already cover parity and a11y on
  real pages.
- Operator-brand switching in the toolbar.
- Moving patterns into `@keboola/design`.
- Stories for `web/src/features/` or whole routes.
