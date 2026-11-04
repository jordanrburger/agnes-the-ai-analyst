import '@testing-library/jest-dom/vitest'
import { TooltipProvider, toast as designToast } from '@keboola/design'
import { act, cleanup, configure } from '@testing-library/react'
import { createElement, type ComponentType, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, vi } from 'vitest'
import { ToastHost } from './patterns/toast'

const realSetTimeout = globalThis.setTimeout

vi.mock('@testing-library/react', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@testing-library/react')>()
  const render: typeof actual.render = ((
    ui: ReactNode,
    options?: { wrapper?: ComponentType<{ children: ReactNode }> },
  ) => {
    const Inner = options?.wrapper
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(TooltipProvider, null, Inner ? createElement(Inner, null, children) : children)
    return actual.render(ui, { ...options, wrapper })
  }) as typeof actual.render
  return { ...actual, render }
})

// vitest runs without `globals`, so Testing Library never registers its own
// auto-cleanup — without this every render leaks into the next test's DOM and
// queries start finding two of everything.
afterEach(async () => {
  cleanup()
  await new Promise((resolve) => realSetTimeout(resolve, 0))
})

let toastRoot: Root | undefined
let toastContainer: HTMLElement | undefined

beforeEach(() => {
  if (typeof document === 'undefined') return
  toastContainer = document.createElement('div')
  toastContainer.dataset.toastHost = ''
  document.body.appendChild(toastContainer)
  toastRoot = createRoot(toastContainer)
  act(() => toastRoot?.render(createElement(ToastHost)))
})

afterEach(() => {
  act(() => {
    designToast.dismiss()
  })
  act(() => toastRoot?.unmount())
  toastContainer?.remove()
  toastRoot = undefined
  toastContainer = undefined
})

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

if (typeof Element !== 'undefined') {
  Element.prototype.hasPointerCapture ??= () => false
  Element.prototype.setPointerCapture ??= () => {}
  Element.prototype.releasePointerCapture ??= () => {}
  Element.prototype.scrollIntoView ??= () => {}
}

if (typeof Range !== 'undefined') {
  Range.prototype.getBoundingClientRect ??= () => new DOMRect()
}

globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
