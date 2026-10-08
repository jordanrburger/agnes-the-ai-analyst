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
import { PaneHostContext } from './PaneHost'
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
    expect(trigger).toHaveFocus()
  })

  it('bounds a default panel at 600px and a wide one at 46rem, never past the viewport', () => {
    const { rerender } = render(
      <SidePanel open onOpenChange={() => {}} title="Default">
        <p>Body</p>
      </SidePanel>,
    )
    expect(screen.getByRole('dialog', { name: 'Default' }).style.width).toBe('min(37.5rem, 100vw)')
    rerender(
      <SidePanel open onOpenChange={() => {}} title="Wide" size="wide">
        <p>Body</p>
      </SidePanel>,
    )
    expect(screen.getByRole('dialog', { name: 'Wide' }).style.width).toBe('min(46rem, 100vw)')
  })

  it('closes via the header close button', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Open panel' }))
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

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

describe('SidePanel hosted in a pane', () => {
  function Hosted({ onOpenChange }: { onOpenChange?: (open: boolean) => void }) {
    const [element, setElement] = useState<HTMLElement | null>(null)
    return (
      <>
        <button type="button">Outside</button>
        <div data-testid="pane">
          <PaneHostContext.Provider value={{ element }}>
            <SidePanel open onOpenChange={(next) => onOpenChange?.(next)} title="Record alpha">
              <p>Body content</p>
            </SidePanel>
          </PaneHostContext.Provider>
          <div ref={setElement} data-testid="host" />
        </div>
      </>
    )
  }

  it('renders inside the pane host, filling it, without an overlay', async () => {
    render(<Hosted />)
    const dialog = await screen.findByRole('dialog', { name: 'Record alpha' })
    expect(screen.getByTestId('host')).toContainElement(dialog)
    expect(dialog.style.position).toBe('absolute')
    expect(dialog.style.width).toBe('100%')
    expect(screen.getByTestId('host').children).toHaveLength(1)
  })

  it('stays open when something outside it is pressed, and closes on its own back control, with no second close button', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Hosted onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    await user.click(screen.getByRole('button', { name: 'Outside' }))
    expect(onOpenChange).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Back to the list' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('shows a back control instead of the X', async () => {
    render(<Hosted />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Back to the list' })).toHaveTextContent('Back')
  })

  it('closes on Escape', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Hosted onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })
})
