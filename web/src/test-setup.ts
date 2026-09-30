import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach } from 'vitest'

// vitest runs without `globals`, so Testing Library never registers its own
// auto-cleanup — without this every render leaks into the next test's DOM and
// queries start finding two of everything.
afterEach(cleanup)

// Testing Library's own `findBy*`/`waitFor` default (1000ms) is tight for the
// FIRST render in a route test file: `createAppRouter` resolves the route's
// full module graph on that first render only (subsequent renders in the same
// file hit vitest's module cache), and pages that pull in more of
// `@keboola/design` (Table, EmptyState, SearchInput) push that one-off cost
// close to the default on a fast machine and past it on CI's slower runner —
// e.g. KnowledgeDigestsPage.test.tsx and data-packages/index.test.tsx's first
// `findByText`/`findByRole` in each file, timing out at ~1.06-1.09s in CI
// (#3039). Every render after the first in the same file stays fast, so this
// is a one-off cold-import cost, not a genuine slow render — bumped here
// rather than per-call so a future page pays the same, known cost without a
// fresh flaky-test investigation.
configure({ asyncUtilTimeout: 5000 })

// jsdom implements neither pointer capture nor scrollIntoView, and the Radix
// primitives under `@keboola/design`'s Select (and its other listbox-style
// controls) call both on open — without these a test that opens one fails
// with `target.hasPointerCapture is not a function`. No-ops are faithful
// enough: jsdom does no layout, so there is nothing to capture or scroll.
if (typeof Element !== 'undefined') {
  Element.prototype.hasPointerCapture ??= () => false
  Element.prototype.setPointerCapture ??= () => {}
  Element.prototype.releasePointerCapture ??= () => {}
  Element.prototype.scrollIntoView ??= () => {}
}
