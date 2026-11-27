import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
  useRouter,
  useRouterState,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { OverflowMenu } from '../../patterns'
import { appSettingsInAgnesHref } from '../artifacts-filters/appRows'
import { AppOperations, opsTabsFor } from './AppOperations'
import { AppSettingsSheet, isAppSheetSection, type AppSettingsSheetProps } from './AppSettingsSheet'
import type { DataAppDetail } from './types'

const APP = {
  slug: 'cfo-daily-os',
  name: 'CFO Daily OS',
  kind: 'hosted',
  state: 'running',
  is_draft: false,
  repo_mode: 'internal',
  visibility: 'groups',
  data_identity: 'owner',
  data_package_ids: [],
  owner_user_id: 'roman',
  owner_email: 'roman@example.com',
  deployed_sha: 'e42166e3b04cd879',
  last_deployment: { sha: 'e42166e3b04cd879', state: 'succeeded', finished_at: null },
  my_role: 'owner',
  my_labels: null,
  can_edit: true,
  alerts_available: false,
  effective_description: 'Statements and signals for the finance team',
} as unknown as DataAppDetail

function fakeApi(): ApiClient {
  const reply = () => Promise.resolve({ data: {}, response: { ok: true, status: 200 } as Response })
  return { GET: vi.fn(reply), POST: vi.fn(reply), PUT: vi.fn(reply) } as unknown as ApiClient
}

function renderAt(path: string, node: () => React.ReactNode) {
  const rootRoute = createRootRoute({
    component: () => (
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>{node()}</TooltipProvider>
      </QueryClientProvider>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<RouterProvider router={router} />)
  return router
}

function renderSheet(over: Partial<AppSettingsSheetProps> = {}) {
  const props: AppSettingsSheetProps = {
    api: fakeApi(),
    app: APP,
    section: 'deploys',
    canManage: true,
    isAdmin: false,
    isOwner: true,
    canBindServiceAccount: false,
    canChat: false,
    agentAccess: false,
    instanceName: 'Agnes',
    onSection: vi.fn(),
    onOps: vi.fn(),
    onClose: vi.fn(),
    ...over,
  }
  const rootRoute = createRootRoute({
    component: () => (
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <AppSettingsSheet {...props} />
        </TooltipProvider>
      </QueryClientProvider>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(<RouterProvider router={router} />)
  return props
}

describe('AppSettingsSheet', () => {
  it('opens deployments full width instead of squeezing them into the sheet', async () => {
    const props = renderSheet()
    expect(await screen.findByText('Live version')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Logs' }))
    expect(props.onOps).toHaveBeenCalledWith('logs')
  })

  it('gives someone who only views the app Details without the operations sections', async () => {
    renderSheet({ canManage: false, isOwner: false, section: 'about' })
    expect((await screen.findAllByText('Details')).length).toBeGreaterThan(0)
    expect(screen.queryByText('Deployments & logs')).toBeNull()
    expect(screen.queryByText('Variables & secrets')).toBeNull()
  })

  it('points an app whose code lives outside Agnes at its repository', async () => {
    renderSheet({
      app: { ...APP, repo_mode: 'external', repo_url: 'https://git.example.com/team/app.git' },
    })
    expect(await screen.findByText('https://git.example.com/team/app.git')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Code' })).toBeNull()
  })

  it('lets the owner add a description from About', async () => {
    renderSheet({ section: 'about', app: { ...APP, effective_description: '' } })
    expect(
      await screen.findByRole('button', {
        name: 'Add a description so people and agents can find this app',
      }),
    ).toBeTruthy()
  })
})

describe('AppSettingsSheet permissions and focus', () => {
  it('shows Code to someone who only views the app, as the app page does', async () => {
    renderSheet({
      canManage: false,
      isOwner: false,
      section: 'code',
      app: { ...APP, my_role: 'viewer', can_edit: false, can_author: false },
    })
    expect(await screen.findByRole('link', { name: 'Code' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Logs' })).toBeNull()
  })

  it('returns focus to the control that opened it when it closes', async () => {
    function Host() {
      const [open, setOpen] = useState(false)
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open settings
          </button>
          {open && (
            <AppSettingsSheet
              api={fakeApi()}
              app={APP}
              section="about"
              canManage
              isAdmin={false}
              isOwner
              canBindServiceAccount={false}
              canChat={false}
              agentAccess={false}
              instanceName="Agnes"
              onSection={vi.fn()}
              onOps={vi.fn()}
              onClose={() => setOpen(false)}
            />
          )}
        </>
      )
    }
    renderAt('/', () => <Host />)
    const trigger = await screen.findByRole('button', { name: 'Open settings' })
    trigger.focus()
    await userEvent.click(trigger)
    await screen.findByRole('dialog')
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(trigger))
  })
})

describe('AppSettingsSheet opened from the app menu', () => {
  it('returns focus to the menu button after the menu item that opened it is gone', async () => {
    function Host() {
      const settings = useRouterState({ select: (state) => state.location.search }) as {
        settings?: string
      }
      const router = useRouter()
      return (
        <>
          <OverflowMenu
            label="More actions"
            items={[{ label: 'Settings', href: '/?settings=about' }]}
          />
          {settings.settings && (
            <AppSettingsSheet
              api={fakeApi()}
              app={APP}
              section="about"
              canManage
              isAdmin={false}
              isOwner
              canBindServiceAccount={false}
              canChat={false}
              agentAccess={false}
              instanceName="Agnes"
              onSection={vi.fn()}
              onOps={vi.fn()}
              onClose={() => router.history.push('/')}
            />
          )}
        </>
      )
    }
    const router = renderAt('/', () => <Host />)
    const follow = (event: MouseEvent) => {
      const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
      if (!anchor || event.defaultPrevented) return
      event.preventDefault()
      router.history.push(anchor.getAttribute('href') ?? '/')
    }
    window.addEventListener('click', follow)
    try {
      const trigger = await screen.findByRole('button', { name: 'More actions' })
      trigger.focus()
      await userEvent.keyboard('{Enter}')
      await userEvent.click(await screen.findByRole('menuitem', { name: 'Settings' }))
      await screen.findByRole('dialog')
      await userEvent.keyboard('{Escape}')
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
      await waitFor(() => expect(document.activeElement).toBe(trigger))
    } finally {
      window.removeEventListener('click', follow)
    }
  })
})

describe('AppOperations', () => {
  it('opens the tab named in the address full width with a way back to the app', async () => {
    const router = renderAt('/?ops=logs', () => (
      <AppOperations
        api={fakeApi()}
        app={APP}
        tab="logs"
        isAdmin={false}
        canChat={false}
        backHref="/apps/view/cfo-daily-os"
      />
    ))
    expect((await screen.findByRole('tab', { name: 'Logs' })).getAttribute('aria-selected')).toBe(
      'true',
    )
    expect(screen.getByRole('link', { name: 'Back to CFO Daily OS' })).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: 'Jobs' }))
    expect(router.state.location.search).toMatchObject({ ops: 'jobs' })
  })
})

describe('sheet and operations addresses', () => {
  it('accepts only known sections', () => {
    expect(isAppSheetSection('agents')).toBe(true)
    expect(isAppSheetSection('nope')).toBe(false)
  })

  it('offers jobs only for apps whose code Agnes hosts', () => {
    expect(opsTabsFor(APP)).toEqual(['deployments', 'logs', 'jobs', 'usage'])
    expect(opsTabsFor({ ...APP, repo_mode: 'external' })).toEqual(['deployments', 'logs', 'usage'])
    expect(opsTabsFor({ ...APP, kind: 'linked' })).toEqual([])
  })

  it('sends Settings on a card to the sheet over the app when it opens in Agnes', () => {
    expect(appSettingsInAgnesHref(APP, true)).toBe('/apps/view/cfo-daily-os?settings=about')
    expect(appSettingsInAgnesHref(APP, true, 'share')).toBeNull()
    expect(appSettingsInAgnesHref(APP, false)).toBeNull()
    expect(appSettingsInAgnesHref({ ...APP, trashed_at: '2026-11-20T10:00:00Z' }, true)).toBeNull()
  })
})
