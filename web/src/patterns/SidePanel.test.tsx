import {
  createMemoryHistory,
  createRoute,
  createRootRoute,
  RouterProvider,
  createRouter,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { SidePanel } from './SidePanel'

function Harness({ onOpenChange }: { onOpenChange?: (open: boolean) => void }) {
  const [open, setOpen] = useState(false)
  const handleChange = (next: boolean) => {
    setOpen(next)
    onOpenChange?.(next)
  }
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open panel
      </button>
      <SidePanel
        open={open}
        onOpenChange={handleChange}
        title="Record alpha"
        subtitle="id: 1"
        footer={<button type="button">Delete</button>}
      >
        <p>Body content</p>
      </SidePanel>
    </>
  )
}

describe('SidePanel', () => {
  it('renders nothing while closed', () => {
    render(<Harness />)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('renders title, subtitle, body and footer once opened', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Open panel' }))
    const dialog = screen.getByRole('dialog', { name: 'Record alpha' })
    expect(dialog).toBeInTheDocument()
    expect(screen.getByText('id: 1')).toBeInTheDocument()
    expect(screen.getByText('Body content')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeInTheDocument()
  })

  it('closes on Escape and returns focus to whatever opened it', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Harness onOpenChange={onOpenChange} />)
    const trigger = screen.getByRole('button', { name: 'Open panel' })
    await user.click(trigger)
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(screen.queryByRole('dialog')).toBeNull()
    // Radix's own restore only fires through `Dialog.Trigger`, which this
    // controlled pattern has no room for (see `SidePanel.tsx`'s doc
    // comment) — `SidePanel` saves/restores the opener itself.
    expect(trigger).toHaveFocus()
  })

  it('closes via the header close button', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Open panel' }))
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

// The pattern this demonstrates for a real route: keep the open record's id
// in a URL search param via `validateSearch`, derive `open` from it, and
// clear the param — never merely flip local state — on `onOpenChange(false)`.
// A tiny standalone router (not the app's `routeTree.gen.ts`) is enough to
// prove the wiring; a real page's version of `Page` below differs only in
// reading its row data from a query keyed on `panel`.
interface PanelSearch {
  panel?: string
}

function validatePanelSearch(raw: Record<string, unknown>): PanelSearch {
  return raw.panel == null ? {} : { panel: String(raw.panel) }
}

function buildRouter(initialPath: string) {
  const rootRoute = createRootRoute()
  const indexRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    validateSearch: validatePanelSearch,
    component: Page,
  })

  function Page() {
    const { panel } = indexRoute.useSearch()
    // `useNavigate`'s search-shape typing resolves through the app-wide
    // `Register` (declared in `src/router.ts` against the real route tree),
    // not this file's own standalone `indexRoute` — a real route under
    // `src/routes/` never hits this, since it IS part of that tree. Cast
    // narrowly to the one shape this demo route actually validates.
    const navigate = indexRoute.useNavigate() as unknown as (opts: { search: PanelSearch }) => void
    return (
      <SidePanel
        open={panel != null}
        onOpenChange={(next) => navigate({ search: { panel: next ? panel : undefined } })}
        title={panel ? `Record ${panel}` : ''}
      >
        <p>Body for {panel}</p>
      </SidePanel>
    )
  }

  const routeTree = rootRoute.addChildren([indexRoute])
  return createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  })
}

describe('SidePanel — URL-addressable open state', () => {
  it('opens from a deep link carrying the record id as a search param', async () => {
    const router = buildRouter('/?panel=alpha')
    render(<RouterProvider router={router} />)
    expect(await screen.findByRole('dialog', { name: 'Record alpha' })).toBeInTheDocument()
    expect(screen.getByText('Body for alpha')).toBeInTheDocument()
  })

  it('renders no panel with no `panel` search param', () => {
    const router = buildRouter('/')
    render(<RouterProvider router={router} />)
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('clears the search param on close, rather than only hiding the panel', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/?panel=alpha')
    render(<RouterProvider router={router} />)
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(router.state.location.search).toEqual({})
  })
})
