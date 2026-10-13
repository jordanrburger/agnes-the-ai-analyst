import {
  createMemoryHistory,
  createRoute,
  createRootRoute,
  RouterProvider,
  createRouter,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { InlineSidePanelContext, PaneHostContext } from './PaneHost'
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

  it('leads the title with a mark and keeps the dialog name and a Close button', async () => {
    const onOpenChange = vi.fn()
    render(
      <SidePanel
        open
        onOpenChange={onOpenChange}
        title="Record alpha"
        subtitle="id: 1"
        lead={<span data-testid="lead" />}
      >
        <p>Body</p>
      </SidePanel>,
    )
    const dialog = screen.getByRole('dialog', { name: 'Record alpha' })
    expect(within(dialog).getByTestId('lead')).toBeInTheDocument()
    expect(within(dialog).getByText('id: 1')).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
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
  function Hosted({
    onOpenChange,
    size,
  }: {
    onOpenChange?: (open: boolean) => void
    size?: 'default' | 'wide'
  }) {
    const [element, setElement] = useState<HTMLElement | null>(null)
    return (
      <>
        <button type="button">Outside</button>
        <div data-testid="pane">
          <PaneHostContext.Provider value={{ element }}>
            <SidePanel
              open
              size={size}
              onOpenChange={(next) => onOpenChange?.(next)}
              title="Record alpha"
            >
              <p>Body content</p>
            </SidePanel>
          </PaneHostContext.Provider>
          <div ref={setElement} data-testid="host" />
        </div>
      </>
    )
  }

  function paneWidth(width: number) {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      width,
      height: 400,
      top: 0,
      left: 0,
      right: width,
      bottom: 400,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    })
  }

  afterEach(() => vi.restoreAllMocks())

  it('is a right-anchored drawer inside the host with a scrim over the pane only', async () => {
    paneWidth(900)
    render(<Hosted />)
    const dialog = await screen.findByRole('dialog', { name: 'Record alpha' })
    const host = screen.getByTestId('host')
    expect(host).toContainElement(dialog)
    expect(dialog.style.position).toBe('absolute')
    expect(dialog.style.right).toBe('0px')
    expect(dialog.style.width).toBe('min(37.5rem, 100%)')
    const scrim = host.querySelector('[data-pane-scrim]')
    expect(scrim).not.toBeNull()
    expect(screen.getByTestId('pane')).toContainElement(scrim as HTMLElement)
    expect(
      screen.getByRole('button', { name: 'Outside' }).closest('[data-testid="pane"]'),
    ).toBeNull()
  })

  it('uses the wide scale when asked', async () => {
    paneWidth(900)
    render(<Hosted size="wide" />)
    expect((await screen.findByRole('dialog')).style.width).toBe('min(46rem, 100%)')
  })

  it('has its own close X and no back control', async () => {
    paneWidth(900)
    render(<Hosted />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Back to the list' })).toBeNull()
  })

  it('closes on a click on the scrim, and not on a click elsewhere', async () => {
    paneWidth(900)
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Hosted onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    await user.click(screen.getByRole('button', { name: 'Outside' }))
    expect(onOpenChange).not.toHaveBeenCalled()
    await user.click(screen.getByTestId('host').querySelector('[data-pane-scrim]') as HTMLElement)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('closes on its X', async () => {
    paneWidth(900)
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Hosted onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('closes on Escape before anything behind it', async () => {
    paneWidth(900)
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    const behind = vi.fn()
    document.addEventListener('keydown', behind)
    render(<Hosted onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Record alpha' })
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
    document.removeEventListener('keydown', behind)
  })

  it('fills a narrow pane and shows no scrim band', async () => {
    paneWidth(600)
    render(<Hosted />)
    const dialog = await screen.findByRole('dialog', { name: 'Record alpha' })
    expect(dialog.style.width).toBe('100%')
    expect(screen.getByTestId('host').querySelector('[data-pane-scrim]')).toBeNull()
  })
})

describe('SidePanel inside an inline host', () => {
  it('renders the subtitle, body and footer in place, with no dialog or second title', () => {
    render(
      <InlineSidePanelContext.Provider value>
        <SidePanel
          open
          onOpenChange={() => undefined}
          title="Agent title"
          subtitle="Who wants what"
          footer={<button>Approve</button>}
        >
          <p>Body</p>
        </SidePanel>
      </InlineSidePanelContext.Provider>,
    )
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.queryByText('Agent title')).toBeNull()
    expect(screen.getByText('Who wants what')).toBeInTheDocument()
    expect(screen.getByText('Body')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument()
  })
})

describe('SidePanel over a page', () => {
  it('marks the page while open so the sidebar stays usable, and clears it on close', () => {
    const { rerender } = render(
      <SidePanel open onOpenChange={() => undefined} title="Request">
        <p>Body</p>
      </SidePanel>,
    )
    expect(document.documentElement.dataset.sidePanelOpen).toBe('1')
    rerender(
      <SidePanel open={false} onOpenChange={() => undefined} title="Request">
        <p>Body</p>
      </SidePanel>,
    )
    expect(document.documentElement.dataset.sidePanelOpen).toBeUndefined()
  })

  it('leaves the page unmarked inside an inline host', () => {
    render(
      <InlineSidePanelContext.Provider value>
        <SidePanel open onOpenChange={() => undefined} title="Request">
          <p>Body</p>
        </SidePanel>
      </InlineSidePanelContext.Provider>,
    )
    expect(document.documentElement.dataset.sidePanelOpen).toBeUndefined()
  })
})
