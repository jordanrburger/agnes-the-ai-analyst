import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import { createAppRouter } from '../../../router'

const STATE = 'abcdefghijklmnopqrstuvwx'
const CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'
const PKCE = `code_challenge=${CHALLENGE}&code_challenge_method=S256`
const assign = vi.fn()
let authorize: Mock<(req: Request) => Promise<Response>>
let sentBody: Record<string, unknown> = {}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  assign.mockReset()
  authorize = vi.fn(async (req: Request) => {
    const body = (await req.json()) as { port?: number; redirect?: string; state: string }
    sentBody = body
    const base =
      body.redirect === 'ios'
        ? 'com.keboola.agnes.ios:/auth/callback'
        : `http://127.0.0.1:${body.port}/callback`
    return json({ redirect_url: `${base}?code=c&state=${body.state}` })
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    if (req.method === 'POST' && url.pathname === '/cli/auth/start') return authorize(req)
    return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
  })
  vi.stubGlobal('location', { ...window.location, assign })
})
afterEach(() => vi.unstubAllGlobals())

function mount(search: string, isAdmin = false) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: isAdmin },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Acme Data Analyst', brand_short: 'Acme' },
    route: '/cli/auth/start',
    routes: [{ path: '/cli/auth/start', spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    api,
    createMemoryHistory({ initialEntries: [`/cli/auth/start${search}`] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('/cli/auth/start', () => {
  it('asks an admin to approve a time-limited elevation and sends its minutes', async () => {
    mount(`?port=54321&state=${STATE}&${PKCE}&elevate=60`, true)
    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Allow full admin access for the Acme Data Analyst CLI',
      }),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Allow for 60 minutes' }))
    await waitFor(() => expect(assign).toHaveBeenCalled())
    expect(sentBody.elevate_minutes).toBe(60)
    expect(sentBody.port).toBe(54321)
  })

  it('tells someone who is not an admin that only an admin can allow it', async () => {
    mount(`?port=54321&state=${STATE}&${PKCE}&elevate=60`)
    expect(await screen.findByText(/Only an admin can allow full admin access/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Allow for/ })).toBeNull()
  })

  it('names the instance and the account the CLI will act as', async () => {
    mount(`?port=54321&state=${STATE}&${PKCE}`)
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Authorize the Acme Data Analyst CLI' }),
    ).toBeTruthy()
    expect(screen.getByText('Acme Analyst')).toBeTruthy()
    expect(screen.getByText('ada@example.com')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Cancel' }).getAttribute('href')).toBe('/')
  })

  it('sends the browser to the loopback URL the server returns', async () => {
    mount(`?port=54321&state=${STATE}&${PKCE}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Authorize' }))
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(`http://127.0.0.1:54321/callback?code=c&state=${STATE}`),
    )
    expect(authorize).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['an array-valued port', `?port=%5B54321%5D&state=${STATE}&${PKCE}`],
    ['a privileged port', `?port=80&state=${STATE}&${PKCE}`],
    ['a short state', `?port=54321&state=short&${PKCE}`],
    [
      'a malformed challenge',
      `?port=54321&state=${STATE}&code_challenge=short&code_challenge_method=S256`,
    ],
    ['no parameters', ''],
    ['both port and redirect', `?port=54321&redirect=ios&state=${STATE}&${PKCE}`],
    ['an unknown redirect', `?redirect=android&state=${STATE}&${PKCE}`],
  ])('refuses %s without calling the server', async (_case, search) => {
    mount(search)
    expect(await screen.findByText(/This sign-in link is invalid/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Authorize' })).toBeNull()
    expect(authorize).not.toHaveBeenCalled()
  })

  it('asks for an upgrade instead of offering Authorize when the sign-in carries no challenge', async () => {
    mount(`?port=54321&state=${STATE}`)
    expect(await screen.findByText(/came from an older Agnes CLI/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Authorize' })).toBeNull()
    expect(authorize).not.toHaveBeenCalled()
  })

  it('sends the challenge with the authorization', async () => {
    mount(`?port=54321&state=${STATE}&${PKCE}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Authorize' }))
    await waitFor(() => expect(authorize).toHaveBeenCalledTimes(1))
    expect(sentBody.code_challenge).toBe(CHALLENGE)
    expect(sentBody.code_challenge_method).toBe('S256')
  })

  it('hands the iPhone app its code through the server-owned redirect', async () => {
    mount(`?redirect=ios&state=${STATE}&${PKCE}`)
    fireEvent.click(await screen.findByRole('button', { name: 'Authorize' }))
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(
        `com.keboola.agnes.ios:/auth/callback?code=c&state=${STATE}`,
      ),
    )
    expect(sentBody.redirect).toBe('ios')
    expect(sentBody.port).toBeUndefined()
  })
})
