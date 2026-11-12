import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { ConnectBanner, ConnectionSource } from '../my-connections/api'
import {
  ConnectionSignInSection,
  needsPersonalSignIn,
  type ConnectReturn,
} from './ConnectionSignInSection'
import { entry } from './fixtures'

const NO_BANNER: ConnectBanner = {
  connected_source: '',
  connected_name: '',
  connect_error: '',
  retry_source: '',
  connect_error_admin_fix_source: '',
}

const calls: { method: string; path: string; search: string }[] = []
let state: { sources: ConnectionSource[]; banner: ConnectBanner }

function source(extra: Partial<ConnectionSource> = {}): ConnectionSource {
  return {
    id: 'linear',
    name: 'Linear',
    auth_kind: 'oauth',
    can_act: true,
    has_secret: false,
    stored: false,
    has_tools: true,
    source_has_tools: true,
    connect_hint: '',
    expires_at: null,
    updated_at: null,
    ...extra,
  } as ConnectionSource
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

beforeEach(() => {
  calls.length = 0
  state = { sources: [source()], banner: NO_BANNER }
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    calls.push({ method: req.method, path: url.pathname, search: url.search })
    if (req.method === 'GET' && url.pathname === '/api/me/connections')
      return json({
        is_admin: false,
        sources: state.sources,
        source_credentials: [],
        banner: url.search ? state.banner : NO_BANNER,
      })
    if (req.method === 'PUT' && url.pathname.endsWith('/my-secret')) {
      state.sources = state.sources.map((s) => ({ ...s, has_secret: true, stored: true }))
      return new Response(null, { status: 204 })
    }
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

const connectionEntry = (scope = 'per_user') =>
  entry('linear', {}, { key: 'mcp_source:linear', kind: 'mcp_source', connection: { scope } })

function mount(arrival: ConnectReturn = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <ConnectionSignInSection
        entry={connectionEntry()}
        api={createApiClient('csrf', 'http://localhost')}
        brand="Agnes"
        isAdmin={false}
        arrival={arrival}
      />
    </QueryClientProvider>,
  )
}

describe('ConnectionSignInSection', () => {
  it('only applies to connections each person signs in to', () => {
    expect(needsPersonalSignIn(connectionEntry('per_user'))).toBe(true)
    expect(needsPersonalSignIn(connectionEntry('shared'))).toBe(false)
    expect(needsPersonalSignIn(entry('file'))).toBe(false)
  })

  it('starts OAuth sign-in so it returns to the Library panel', async () => {
    mount()
    const link = await screen.findByRole('link', { name: 'Connect with Linear' })
    expect(link.getAttribute('href')).toBe('/api/mcp/sources/linear/oauth/authorize?origin=library')
    expect(screen.getByText('Sign in needed')).toBeTruthy()
  })

  it('says the sign-in worked after returning from the provider', async () => {
    state.sources = [source({ has_secret: true, stored: true })]
    state.banner = { ...NO_BANNER, connected_source: 'linear', connected_name: 'Linear' }
    mount({ connected: 'linear' })
    expect(await screen.findByText('Signed in. Agnes can now call it as you.')).toBeTruthy()
    expect(screen.getByText('Connected')).toBeTruthy()
    expect(calls[0]?.search).toBe('?connected=linear')
  })

  it('says why the sign-in failed', async () => {
    state.banner = { ...NO_BANNER, connect_error: 'you declined the authorization request' }
    mount({ connect_error: 'as_denied', retry: 'linear' })
    expect(
      await screen.findByText('Sign-in failed: you declined the authorization request.'),
    ).toBeTruthy()
  })

  it("keeps another connection's sign-in failure out of this panel", async () => {
    state.banner = { ...NO_BANNER, connect_error: 'you declined the authorization request' }
    mount({ connect_error: 'as_denied', retry: 'notion' })
    expect(await screen.findByText('Sign in needed')).toBeTruthy()
    expect(screen.queryByText(/Sign-in failed/)).toBeNull()
    expect(calls[0]?.search).toBe('')
  })

  it('saves a personal token without leaving the panel', async () => {
    state.sources = [source({ auth_kind: 'secret' })]
    mount()
    await userEvent.type(await screen.findByLabelText('Your token for Linear'), 'tok-123')
    await userEvent.click(screen.getByRole('button', { name: 'Connect' }))
    await waitFor(() => expect(screen.getByText('Connected')).toBeTruthy())
    expect(
      calls.some((c) => c.method === 'PUT' && c.path === '/api/mcp/sources/linear/my-secret'),
    ).toBe(true)
  })
})
