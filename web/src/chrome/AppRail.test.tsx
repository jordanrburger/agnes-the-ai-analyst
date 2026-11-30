import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Nav } from '../bootstrap'
import { AppRail } from './AppRail'

const admin: NonNullable<Nav['admin']> = {
  home: { label: 'Overview', href: '/admin' },
  sections: [
    {
      key: 'access',
      label: 'Access',
      icon: 'users',
      href: '/admin/users',
      match: ['/admin/users'],
      tabs: [],
      items: [],
    },
  ],
  docs: [],
  attention: {},
  hints: {},
}

const nav: Nav = {
  home: '/dashboard',
  style: 'rail',
  brand: {
    name: 'Agnes',
    short: 'Agnes',
    instance: 'Acme',
    logo: null,
    logo_mark: null,
    orb: '',
  },
  user: { name: 'A', email: 'a@x', picture: null, admin: true, admin_paused: false },
  can: { can_notifications: true, can_chat: true },
  bell: { needs_you: 0, needs_you_new: false, updates_unread: false, label: 'Inbox' },
  agent_attention: 0,
  logout: '/auth/logout',
  admin,
}

function renderRail(at: string, can: Nav['can'] = {}) {
  const history = createMemoryHistory({ initialEntries: [at] })
  const shown = { ...nav, can: { ...nav.can, ...can } }
  const rootRoute = createRootRoute({ component: () => <AppRail nav={shown} /> })
  const router = createRouter({ routeTree: rootRoute, history })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('{}', { headers: { 'content-type': 'application/json' } })),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AppRail in admin mode', () => {
  it('leads the brand home, not to the admin overview', async () => {
    renderRail('/admin/users')
    const brand = await screen.findByRole('link', { name: 'Home' })
    expect(brand).toHaveAttribute('href', '/dashboard')
    expect(brand).not.toHaveTextContent('Acme')
  })

  it('drops the Inbox row and keeps API docs in the help menu', async () => {
    renderRail('/admin/users')
    await screen.findByRole('navigation', { name: 'Admin' })
    expect(screen.queryByRole('link', { name: 'Inbox' })).toBeNull()
    expect(screen.queryByRole('button', { name: /docs/i, hidden: true })).toBeNull()
    expect(screen.getByRole('menuitem', { name: 'API docs', hidden: true })).toHaveAttribute(
      'href',
      '/documentation/api',
    )
  })
})

describe('AppRail in the app', () => {
  it('reaches admin from the account menu, not a rail row', async () => {
    renderRail('/library')
    await screen.findByRole('navigation', { name: 'Primary' })
    expect(screen.getByRole('link', { name: 'Inbox' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Admin' })).toBeNull()
    expect(screen.getByRole('menuitem', { name: 'Admin', hidden: true })).toHaveAttribute(
      'href',
      '/admin',
    )
  })
})

describe('AppRail with the Brain switch', () => {
  const rowIds = () =>
    new Set(Array.from(document.querySelectorAll('nav a[id^="nav-"]'), (row) => row.id))

  it.each([false, true])(
    'replaces Library, Decisions and Memory with Brain (named destinations %s)',
    async (named) => {
      renderRail('/library', {
        knowledge_enabled: true,
        can_company_decisions: true,
        named_browse_destinations: named,
      })
      await screen.findByRole('navigation', { name: 'Primary' })
      const ids = rowIds()
      expect(ids.has('nav-knowledge')).toBe(true)
      for (const gone of ['nav-decisions', 'nav-artefacts', 'nav-memory'])
        expect(ids.has(gone)).toBe(false)
    },
  )

  it.each([false, true])(
    'keeps Library and Decisions, and Memory only as a named destination, when off (named %s)',
    async (named) => {
      renderRail('/library', {
        knowledge_enabled: false,
        can_company_decisions: true,
        named_browse_destinations: named,
      })
      await screen.findByRole('navigation', { name: 'Primary' })
      const ids = rowIds()
      expect(ids.has('nav-knowledge')).toBe(false)
      expect(ids.has('nav-decisions')).toBe(true)
      expect(ids.has('nav-artefacts')).toBe(true)
      expect(ids.has('nav-memory')).toBe(named)
    },
  )

  it('Brain opens the Brain list while brain pages are on', async () => {
    renderRail('/library', { knowledge_enabled: true, brain_pages: true })
    await screen.findByRole('navigation', { name: 'Primary' })
    expect(screen.getByRole('link', { name: 'Brain' })).toHaveAttribute(
      'href',
      '/artifacts?origin=brain',
    )
  })

  it('Brain is unchanged while brain pages are off', async () => {
    renderRail('/library', { knowledge_enabled: true, brain_pages: false })
    await screen.findByRole('navigation', { name: 'Primary' })
    expect(screen.getByRole('link', { name: 'Brain' })).toHaveAttribute('href', '/knowledge')
  })
})
