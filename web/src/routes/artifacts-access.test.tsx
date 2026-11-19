import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { navigation, requestedOn } from '../features/artifact-access/AccessRequestPage'
import { createAppRouter } from '../router'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: Request[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  window.sessionStorage.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    requests.push(req.clone())
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const MINE = 'GET /api/artifacts/access-requests/mine'
const CREATE = 'POST /api/artifacts/access-requests'

function mount(url = '/artifacts-access?share=abc123') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-me', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: '/artifacts-access',
    routes: [{ path: '/artifacts-access', spa: true }],
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [url] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('ArtifactsAccessPage', () => {
  it('shows the form with the exact copy and no artifact details', async () => {
    handlers.set(MINE, () => json({ state: 'form', request: null, reader_url: null }))
    mount()
    expect(
      await screen.findByRole('heading', { name: 'You need access to this artifact.' }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Signed in as ada@example\.com\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Switch account' })).toHaveAttribute(
      'href',
      '/auth/logout',
    )
    expect(screen.getByLabelText('Message to the owner (optional)')).toHaveAttribute(
      'maxlength',
      '1000',
    )
    expect(screen.getByText('0 / 1000')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Your name, email and message will be visible to the owner and your admins.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Request access' })).toBeInTheDocument()
    expect(new URL(requests[0]!.url).searchParams.get('share_id')).toBe('abc123')
  })

  it('frames the page like the viewer and names the owner when the context is present', async () => {
    handlers.set(MINE, () =>
      json({
        state: 'form',
        request: null,
        reader_url: null,
        context: {
          owner_name: 'Olga Owner',
          recipient: 'owner',
          updated_at: '2026-10-01T10:00:00Z',
        },
      }),
    )
    mount()
    expect(
      await screen.findByRole('heading', { name: 'You need access to this artifact' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Request access' })).toBeInTheDocument()
    expect(screen.getByText('Your request goes to')).toBeInTheDocument()
    expect(screen.getByText('Olga Owner, the owner')).toBeInTheDocument()
    expect(screen.getByText('Last updated')).toBeInTheDocument()
    expect(
      screen.getByText('If the owner has left, Acme Analyst sends it to your admins instead.'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Message to the owner (optional)')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Request access' })).toBeInTheDocument()
    const backs = screen.getAllByRole('link', { name: 'Back to Artifacts' })
    expect(backs.map((link) => link.getAttribute('href'))).toEqual(['/artifacts', '/artifacts'])
  })

  it('sends the request to the admins when the owner cannot take it', async () => {
    handlers.set(MINE, () =>
      json({
        state: 'form',
        request: null,
        reader_url: null,
        context: { owner_name: null, recipient: 'admins', updated_at: null },
      }),
    )
    mount()
    expect(await screen.findByText('Your admins')).toBeInTheDocument()
    expect(screen.queryByText('Last updated')).toBeNull()
    expect(
      screen.getByText(
        'The owner can’t take requests, so Acme Analyst sends it to your admins instead.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Message to your admins (optional)')).toBeInTheDocument()
  })

  it('shows when the request was sent and what happens next, with no second form', async () => {
    const sent = new Date(Date.now() - 20 * 60_000).toISOString()
    let state: unknown = {
      state: 'form',
      request: null,
      reader_url: null,
      context: { owner_name: 'Olga Owner', recipient: 'owner', updated_at: null },
    }
    handlers.set(MINE, () => json(state))
    handlers.set(CREATE, () => {
      state = {
        state: 'pending',
        request: { id: 'r1', created_at: sent },
        reader_url: null,
        context: { owner_name: 'Olga Owner', recipient: 'owner', updated_at: null },
      }
      return json({ id: 'r1', status: 'pending', created_at: sent }, 201)
    })
    mount()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Request access' }))
    expect(
      await screen.findByRole('heading', { name: 'Request sent 20 minutes ago' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText(
        'Olga Owner gets an email and a notice in Acme Analyst. You get a notice when they answer, and this link opens the artifact.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Sent to')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Request access' })).toBeNull()
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('tells a declined requester when they can ask again', async () => {
    handlers.set(MINE, () =>
      json({
        state: 'declined',
        request: null,
        reader_url: null,
        context: { owner_name: 'Olga Owner', recipient: 'owner', updated_at: null },
      }),
    )
    mount()
    expect(
      await screen.findByRole('heading', { name: 'Your request was declined' }),
    ).toBeInTheDocument()
    expect(screen.getByText('You can ask again in a few days.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Request access' })).toBeNull()
  })

  it('counts typed characters and sends the message, then shows the pending state', async () => {
    let state: unknown = { state: 'form', request: null, reader_url: null }
    handlers.set(MINE, () => json(state))
    handlers.set(CREATE, async (req) => {
      const body = await req.json()
      expect(body).toEqual({ share_id: 'abc123', message: 'please' })
      state = {
        state: 'pending',
        request: { id: 'r1', created_at: '2026-10-05T10:00:00Z' },
        reader_url: null,
      }
      return json({ id: 'r1', status: 'pending', created_at: '2026-10-05T10:00:00Z' }, 201)
    })
    mount()
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Message to the owner (optional)'), 'please')
    expect(screen.getByText('6 / 1000')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Request access' }))
    expect(
      await screen.findByText(`Request sent on ${requestedOn('2026-10-05T10:00:00Z')}.`),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Request access' })).toBeNull()
  })

  it('renders the pending state', async () => {
    handlers.set(MINE, () =>
      json({
        state: 'pending',
        request: { id: 'r1', created_at: '2026-10-01T10:00:00Z' },
        reader_url: null,
      }),
    )
    mount()
    expect(
      await screen.findByText(`Request sent on ${requestedOn('2026-10-01T10:00:00Z')}.`),
    ).toBeInTheDocument()
  })

  it('renders the declined state', async () => {
    handlers.set(MINE, () => json({ state: 'declined', request: null, reader_url: null }))
    mount()
    expect(await screen.findByText('Your request was declined.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Request access' })).toBeNull()
  })

  it('opens the reader URL when the caller already has access', async () => {
    const go = vi.spyOn(navigation, 'go').mockImplementation(() => {})
    handlers.set(MINE, () =>
      json({ state: 'has_access', request: null, reader_url: 'https://reader.example.com/p/abc' }),
    )
    mount()
    await waitFor(() => expect(go).toHaveBeenCalledWith('https://reader.example.com/p/abc'))
  })

  it('does not bounce back to the reader a second time within a minute', async () => {
    const go = vi.spyOn(navigation, 'go').mockImplementation(() => {})
    window.sessionStorage.setItem(
      'artifact-access-redirect:ada@example.com:abc123',
      JSON.stringify([Date.now()]),
    )
    handlers.set(MINE, () =>
      json({ state: 'has_access', request: null, reader_url: 'https://reader.example.com/p/abc' }),
    )
    mount()
    expect(await screen.findByText('Could not load this page. Try again.')).toBeInTheDocument()
    expect(go).not.toHaveBeenCalled()
  })

  it('does not block another account that opens the same link in the same tab', async () => {
    const go = vi.spyOn(navigation, 'go').mockImplementation(() => {})
    window.sessionStorage.setItem(
      'artifact-access-redirect:bob@example.com:abc123',
      JSON.stringify([Date.now()]),
    )
    handlers.set(MINE, () =>
      json({ state: 'has_access', request: null, reader_url: 'https://reader.example.com/p/abc' }),
    )
    mount()
    await waitFor(() => expect(go).toHaveBeenCalledWith('https://reader.example.com/p/abc'))
  })

  it('shows the not-found view on 404 without any artifact details', async () => {
    handlers.set(MINE, () => json({ detail: { error: 'not_found' } }, 404))
    mount()
    expect(await screen.findByText('This page could not be found.')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'You need access to this artifact.' })).toBeNull()
  })

  it('shows the not-found view without a share parameter and calls nothing', async () => {
    mount('/artifacts-access')
    expect(await screen.findByText('This page could not be found.')).toBeInTheDocument()
    expect(requests).toHaveLength(0)
  })

  it.each([
    [422, 'Your message is too long. The limit is 1000 characters.'],
    [429, 'You have sent too many access requests today. Try again tomorrow.'],
    [409, 'Your last request was declined recently. You can ask again in a few days.'],
    [500, 'The request could not be sent. Try again.'],
  ])('reports a %i from the request in readable words', async (status, text) => {
    handlers.set(MINE, () => json({ state: 'form', request: null, reader_url: null }))
    handlers.set(CREATE, () => json({ detail: { error: 'x' } }, status))
    mount()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Request access' }))
    expect(await screen.findByText(text)).toBeInTheDocument()
  })
})
