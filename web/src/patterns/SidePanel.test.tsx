import {
  createMemoryHistory,
  createRoute,
  createRootRoute,
  RouterProvider,
  createRouter,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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

describe('SidePanel modeless over a pane', () => {
  function Modeless({ onOpenChange }: { onOpenChange: (open: boolean) => void }) {
    const [element, setElement] = useState<HTMLElement | null>(null)
    return (
      <>
        <button type="button">Outside</button>
        <PaneHostContext.Provider value={{ element }}>
          <div ref={setElement} data-testid="host">
            <button type="button">Another card</button>
            {element && (
              <SidePanel modeless size="narrow" open onOpenChange={onOpenChange} title="Step one">
                <label>
                  Task
                  <input />
                </label>
              </SidePanel>
            )}
          </div>
        </PaneHostContext.Provider>
      </>
    )
  }

  it('lies over the pane at 26rem with no scrim, and a click beside it does not close it', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Modeless onOpenChange={onOpenChange} />)
    const dialog = await screen.findByRole('dialog', { name: 'Step one' })
    expect(dialog.style.width).toBe('min(26rem, 100%)')
    expect(screen.getByTestId('host').querySelector('[data-pane-scrim]')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Another card' }))
    await user.click(screen.getByRole('button', { name: 'Outside' }))
    expect(onOpenChange).not.toHaveBeenCalled()
  })

  it('closes on Escape from inside its pane, not from elsewhere on the page', async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(<Modeless onOpenChange={onOpenChange} />)
    await screen.findByRole('dialog', { name: 'Step one' })
    screen.getByRole('button', { name: 'Outside' }).focus()
    await user.keyboard('{Escape}')
    expect(onOpenChange).not.toHaveBeenCalled()
    screen.getByRole('button', { name: 'Another card' }).focus()
    await user.keyboard('{Escape}')
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('closes without asking about typed input, even with unsaved_changes_guard on', async () => {
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { unsaved_changes_guard: true } })
    document.body.append(bootstrap)
    try {
      const user = userEvent.setup()
      const onOpenChange = vi.fn()
      render(<Modeless onOpenChange={onOpenChange} />)
      await user.type(await screen.findByRole('textbox', { name: 'Task' }), 'changed')
      await user.click(screen.getByRole('button', { name: 'Close' }))
      expect(onOpenChange).toHaveBeenCalledWith(false)
      expect(screen.queryByRole('alertdialog')).toBeNull()
    } finally {
      bootstrap.remove()
    }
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

function stubDesktop() {
  vi.stubGlobal(
    'matchMedia',
    (query: string) =>
      ({
        matches: false,
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList,
  )
}

function Docked({
  onOpenChange = () => undefined,
  docked = true,
}: {
  onOpenChange?: (open: boolean) => void
  docked?: boolean
}) {
  const [tab, setTab] = useState('runs')
  return (
    <SidePanel
      open
      docked={docked}
      onOpenChange={onOpenChange}
      title="Close checker"
      closeLabel="Close agent panel"
      tabs={{
        value: tab,
        onChange: setTab,
        items: [
          { value: 'runs', label: 'Runs', flag: 'Needs your attention' },
          { value: 'about', label: 'About' },
        ],
      }}
    >
      <p>{`Showing ${tab}`}</p>
    </SidePanel>
  )
}

describe('SidePanel docked', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('sits in place as a named region with its tabs and Close on one header row', async () => {
    stubDesktop()
    const onOpenChange = vi.fn()
    const user = userEvent.setup()
    render(<Docked onOpenChange={onOpenChange} />)
    const region = screen.getByRole('region', { name: 'Close checker' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(within(region).getByRole('img', { name: 'Needs your attention' })).toBeInTheDocument()
    expect(within(region).getByRole('radiogroup')).toBeInTheDocument()
    await user.click(within(region).getByRole('radio', { name: 'About' }))
    const about = within(region).getByRole('radio', { name: 'About' })
    expect(about).toBeChecked()
    expect(within(region).getByText('Showing about')).toBeInTheDocument()
    expect(within(region).queryByRole('heading', { name: 'Close checker' })).toBeNull()
    await user.click(within(region).getByRole('button', { name: 'Close agent panel' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('renders nothing while closed', () => {
    stubDesktop()
    render(
      <SidePanel open={false} docked onOpenChange={() => undefined} title="Panel">
        <p>Body</p>
      </SidePanel>,
    )
    expect(screen.queryByRole('region', { name: 'Panel' })).toBeNull()
  })

  it('shows an undocked panel as the overlay sheet, with the tabs pinned above the body', async () => {
    stubDesktop()
    render(<Docked docked={false} />)
    const dialog = await screen.findByRole('dialog', { name: 'Close checker' })
    const tablist = within(dialog).getByRole('radiogroup')
    expect(within(tablist).getByRole('radio', { name: /Runs/ })).toBeInTheDocument()
    expect(
      within(dialog).getByText('Showing runs').closest('[class*="side-panel__tabrow"]'),
    ).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Close agent panel' })).toBeInTheDocument()
  })

  it('puts the action bar and Close on the header row above the title block', async () => {
    stubDesktop()
    const onOpenChange = vi.fn()
    render(
      <SidePanel
        open
        docked
        onOpenChange={onOpenChange}
        title="Orders"
        lead={<span data-testid="lead" />}
        bar={{
          buttons: <button type="button">Share</button>,
          fullPage: { href: '/orders/1', label: 'Open full page' },
        }}
      >
        <p>Body</p>
      </SidePanel>,
    )
    const region = screen.getByRole('region', { name: 'Orders' })
    expect(within(region).getByRole('heading', { name: 'Orders' })).toBeInTheDocument()
    expect(within(region).getByRole('button', { name: 'Share' })).toBeInTheDocument()
    expect(within(region).getByRole('link', { name: 'Open full page' })).toHaveAttribute(
      'href',
      '/orders/1',
    )
    await userEvent.click(within(region).getByRole('button', { name: 'Close' }))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('exposes the scrolling body to a feed', () => {
    stubDesktop()
    const onBodyScroll = vi.fn()
    render(
      <SidePanel
        open
        docked
        onOpenChange={() => undefined}
        title="Feed"
        onBodyScroll={onBodyScroll}
      >
        <p>Body</p>
      </SidePanel>,
    )
    fireEvent.scroll(screen.getByText('Body').parentElement as HTMLElement)
    expect(onBodyScroll).toHaveBeenCalled()
  })

  it('exposes the scrolling body to a feed in the overlay sheet', async () => {
    stubDesktop()
    const onBodyScroll = vi.fn()
    render(
      <SidePanel open onOpenChange={() => undefined} title="Feed" onBodyScroll={onBodyScroll}>
        <p>Body</p>
      </SidePanel>,
    )
    await screen.findByRole('dialog', { name: 'Feed' })
    fireEvent.scroll(screen.getByText('Body').parentElement as HTMLElement)
    expect(onBodyScroll).toHaveBeenCalled()
  })
})

describe('SidePanel fill', () => {
  afterEach(() => vi.unstubAllGlobals())

  const FILL = 'side-panel__body--fill'

  it('marks the docked body', () => {
    stubDesktop()
    render(
      <SidePanel open docked fill onOpenChange={() => undefined} title="Panel">
        <p>Body</p>
      </SidePanel>,
    )
    expect(screen.getByText('Body').parentElement?.className).toContain(FILL)
  })

  it('marks the sheet body, with and without tabs', async () => {
    stubDesktop()
    const { unmount } = render(
      <SidePanel open fill onOpenChange={() => undefined} title="Plain">
        <p>Body</p>
      </SidePanel>,
    )
    expect((await screen.findByText('Body')).parentElement?.className).toContain(FILL)
    unmount()
    render(
      <SidePanel
        open
        fill
        onOpenChange={() => undefined}
        title="Tabbed"
        tabs={{ value: 'a', onChange: () => undefined, items: [{ value: 'a', label: 'A' }] }}
      >
        <p>Tabbed body</p>
      </SidePanel>,
    )
    expect((await screen.findByText('Tabbed body')).parentElement?.className).toContain(FILL)
  })

  it('leaves the body alone without fill', () => {
    stubDesktop()
    render(
      <SidePanel open docked onOpenChange={() => undefined} title="Panel">
        <p>Body</p>
      </SidePanel>,
    )
    expect(screen.getByText('Body').parentElement?.className).not.toContain(FILL)
  })
})
