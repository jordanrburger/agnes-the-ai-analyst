import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import {
  WORKSPACE_ATTENTION,
  WORKSPACE_HISTORY,
  WORKSPACE_ITEMS,
  WORKSPACE_SETUP,
  workspaceIndex,
  workspaceNav,
  type WorkspaceSettings,
} from './fixtures/settings'
import { SettingsOverview, type SettingsOverviewProps } from './SettingsOverview'

const DATA: WorkspaceSettings = { items: WORKSPACE_ITEMS }

function props(overrides: Partial<SettingsOverviewProps<WorkspaceSettings>> = {}) {
  return {
    query: { isPending: false, isError: false, data: DATA },
    header: () => ({ title: 'Instance settings' }),
    nav: () => workspaceNav('overview'),
    attention: () => WORKSPACE_ATTENTION,
    setup: () => WORKSPACE_SETUP,
    history: () => WORKSPACE_HISTORY,
    historyHref: '/settings/history',
    search: {
      index: workspaceIndex,
      answers: (q: string) => (/who.*sign/i.test(q) ? ['access.domains'] : []),
    },
    loading: <p>Loading…</p>,
    ...overrides,
  } satisfies SettingsOverviewProps<WorkspaceSettings>
}

function renderOverview(pageProps: SettingsOverviewProps<WorkspaceSettings>) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const rootRoute = createRootRoute()
  const page = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => <SettingsOverview {...pageProps} />,
  })
  const area = createRoute({
    getParentRoute: () => rootRoute,
    path: '/settings/$area',
    component: () => <p>Area page</p>,
  })
  const router = createRouter({ routeTree: rootRoute.addChildren([page, area]), history })
  render(<RouterProvider router={router} />)
  return router
}

describe('SettingsOverview', () => {
  it('lists what needs attention with a link to fix it', async () => {
    renderOverview(props())
    const card = await screen.findByRole('heading', { name: 'Needs attention' })
    expect(card).toBeInTheDocument()
    expect(screen.getByText('Anyone with a Google account can sign in.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Restrict to your domain' })).toHaveAttribute(
      'href',
      '/settings/access#setting-access-domains',
    )
  })

  it('says so when nothing needs attention', async () => {
    renderOverview(
      props({
        attention: () => [],
        setup: () => WORKSPACE_SETUP.map((s) => ({ ...s, done: true })),
      }),
    )
    expect(await screen.findByText('Nothing needs your attention.')).toBeInTheDocument()
  })

  it('never shows an all-clear while the checks load or after they fail', async () => {
    const { unmount } = (() => {
      renderOverview(props({ attention: () => [], loadState: { checks: 'loading' } }))
      return { unmount: () => document.body.replaceChildren() }
    })()
    expect(await screen.findByText('Checking the server…')).toBeInTheDocument()
    expect(screen.queryByText('Nothing needs your attention.')).toBeNull()
    unmount()
    renderOverview(props({ attention: () => [], loadState: { checks: 'failed' } }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't run the server checks")
    expect(screen.queryByText('Nothing needs your attention.')).toBeNull()
  })

  it('says when the history could not load', async () => {
    renderOverview(
      props({
        mode: 'history',
        history: () => undefined,
        loadState: { checks: 'ready', history: 'failed' },
      }),
    )
    expect(await screen.findByRole('alert')).toHaveTextContent("Couldn't load the history")
  })

  it('lists unfinished setup steps after the problems, without repeating one', async () => {
    renderOverview(props())
    expect(await screen.findByText(/setup 2 of 3 done/)).toBeInTheDocument()
    const items = screen.getAllByRole('listitem').map((li) => li.textContent ?? '')
    const problem = items.findIndex((t) => t.includes('Anyone with a Google account'))
    const step = items.findIndex((t) => t.includes('Restrict sign-in'))
    expect(problem).toBeGreaterThanOrEqual(0)
    expect(step).toBeGreaterThan(problem)
  })

  it('does not repeat a setup step that is already listed as a problem', async () => {
    renderOverview(
      props({
        setup: () => [
          {
            id: 'signin',
            label: 'Restrict sign-in',
            done: false,
            href: WORKSPACE_ATTENTION[0]!.href,
          },
        ],
      }),
    )
    await screen.findByText('Anyone with a Google account can sign in.')
    expect(screen.queryByText('Restrict sign-in')).toBeNull()
  })

  it('hides setup when every step is done', async () => {
    renderOverview(props({ setup: () => WORKSPACE_SETUP.map((s) => ({ ...s, done: true })) }))
    await screen.findByRole('heading', { name: 'Needs attention' })
    expect(screen.queryByRole('heading', { name: 'Finish setting up' })).toBeNull()
  })

  it('leaves areas to the sidebar, which opens them inside the app', async () => {
    const router = renderOverview(props())
    await screen.findByRole('heading', { name: 'Needs attention' })
    expect(screen.queryByRole('region', { name: 'Areas' })).toBeNull()
    const link = screen.getAllByRole('link', { name: /Look & feel/ })[0] as HTMLElement
    await userEvent.click(link)
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/look'))
    expect(await screen.findByText('Area page')).toBeInTheDocument()
  })

  it('opens the best answer when Enter is pressed in search', async () => {
    const router = renderOverview(props())
    await userEvent.type(await screen.findByLabelText('Search settings'), 'who can sign in{Enter}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/access'))
  })

  it('answers a question first in search', async () => {
    renderOverview(props())
    await userEvent.type(await screen.findByLabelText('Search settings'), 'who can sign in')
    const best = await screen.findByRole('heading', { name: 'Best answer' })
    expect(best).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Needs attention' })).toBeNull()
  })

  it('shows recent changes and the full history in history mode', async () => {
    renderOverview(props({ mode: 'history' }))
    expect(await screen.findByRole('heading', { name: 'All changes' })).toBeInTheDocument()
    expect(screen.getByText('Storage API key: updated')).toBeInTheDocument()
    expect(screen.queryByLabelText('Search settings')).toBeNull()
  })

  it('opens the history already filtered to one area', async () => {
    renderOverview(
      props({
        mode: 'history',
        initialArea: 'look',
        history: () => [
          { ...WORKSPACE_HISTORY[0]!, areas: ['look'] },
          { ...WORKSPACE_HISTORY[1]!, areas: ['access'] },
        ],
      }),
    )
    expect(await screen.findByText('Instance name: Acme → Acme Analytics')).toBeInTheDocument()
    expect(screen.queryByText('Storage API key: updated')).toBeNull()
  })

  it('shows a restart banner and the operator hint when it cannot restart itself', async () => {
    renderOverview(
      props({
        restart: () => ({
          pending: [{ key: 'look.retention', label: 'Keep activity for', areaName: 'Look & feel' }],
          canRestart: false,
          reason: "This server can't restart itself.",
        }),
      }),
    )
    expect(await screen.findByText("1 saved change isn't live yet.")).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'What to ask your operator' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Ask your server operator to restart Agnes',
    })
    expect(dialog).toHaveTextContent('Keep activity for')
  })

  it('restarts from the banner when it can', async () => {
    const onRestart = vi.fn().mockResolvedValue('Restarting. This takes about a minute.')
    renderOverview(
      props({
        restart: () => ({
          pending: [{ key: 'a', label: 'Web chat', areaName: 'Chat' }],
          canRestart: true,
          onRestart,
        }),
      }),
    )
    const banner = await screen.findByRole('status')
    await userEvent.click(within(banner).getByRole('button', { name: 'Restart now' }))
    const dialog = await screen.findByRole('dialog', { name: 'Restart Agnes?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Restart now' }))
    expect(await screen.findByText('Restarting. This takes about a minute.')).toBeInTheDocument()
  })
})
