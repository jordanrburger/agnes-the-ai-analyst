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

function renderRail(at: string) {
  const history = createMemoryHistory({ initialEntries: [at] })
  const rootRoute = createRootRoute({ component: () => <AppRail nav={nav} /> })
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
