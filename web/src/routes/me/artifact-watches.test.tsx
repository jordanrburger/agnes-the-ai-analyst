import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PAGE = '/me/artifact-watches'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const calls: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const AGENT_CHANNEL = {
  id: 'ch-agent',
  name: 'Policy digest',
  target_kind: 'agent',
  agent_id: 'a1',
  agent_slug: 'artifact-watcher',
  deliver_to: 'telegram',
  digest_minutes: 60,
  is_default: true,
  active: true,
  watch_count: 2,
  last_status: 'dispatched',
  last_delivery_at: '2026-10-29T09:00:00Z',
  last_run: { status: 'succeeded', finished_at: '2026-10-29T09:01:00Z', session_id: 's-1' },
}

const URL_CHANNEL = {
  id: 'ch-url',
  name: 'My URL',
  target_kind: 'url',
  url: 'https://hooks.example.com/agnes',
  digest_minutes: 0,
  is_default: false,
  active: false,
  watch_count: 0,
  last_status: 'failed',
  last_error: 'HTTP 500',
}

const WATCH = {
  id: 'w1',
  artifact_id: 'art-1',
  artifact_title: 'Travel policy',
  channel_id: 'ch-agent',
  channel_name: 'Policy digest',
  channel_is_default: true,
  events: ['version', 'comment'],
}

function channelsBody(over: Record<string, unknown> = {}) {
  return {
    data: [AGENT_CHANNEL, URL_CHANNEL],
    default_channel_id: 'ch-agent',
    agent_runs_available: true,
    max_channels: 20,
    surface_status: { agnes: 'ready', telegram: 'ready', slack: 'not_configured' },
    surfaces: { agnes: true, telegram: true, slack: false },
    ...over,
  }
}

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const target = typeof input === 'string' ? new URL(input, 'http://localhost').href : input
    const req = new Request(target, init ? { ...init, signal: undefined } : init)
    const url = new URL(req.url)
    const text = req.method === 'GET' ? '' : await req.clone().text()
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${url.pathname}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  delete document.documentElement.dataset.look
})

function mount(overrides: Record<string, Handler> = {}, entry = PAGE, channelEdit = false) {
  handlers.set('GET /api/me/artifact-watch-channels', () => json(channelsBody()))
  handlers.set('GET /api/me/artifact-watches', () => json({ data: [WATCH] }))
  handlers.set('GET /api/v1/agents', () => json({ data: [{ id: 'a1', name: 'Watcher Ada' }] }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: [{ path: PAGE, spa: true }],
    ...(channelEdit
      ? {
          switches: {
            plugins_destination: false,
            agents_inbox_next: false,
            watch_channel_edit: true,
          },
        }
      : {}),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [entry] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

async function rowAction(user: ReturnType<typeof userEvent.setup>, channel: string, label: string) {
  await user.click(await screen.findByRole('button', { name: `Actions for ${channel}` }))
  await user.click(await screen.findByRole('menuitem', { name: label }))
}

describe('/me/artifact-watches', () => {
  it('lists channels and watched artifacts with their states', async () => {
    mount()
    expect(await screen.findByRole('heading', { name: 'What you follow' })).toBeInTheDocument()
    expect(await screen.findByText('Policy digest')).toBeInTheDocument()
    expect(screen.getByText('Default')).toBeInTheDocument()
    expect(
      await screen.findByText(/Watcher Ada → Telegram, hourly · 2 watched/),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "Open the agent's answer" })).toHaveAttribute(
      'href',
      '/chat?session=s-1',
    )
    expect(
      screen.getByText(/a signed POST to https:\/\/hooks.example.com\/agnes/),
    ).toBeInTheDocument()
    expect(screen.getByText(/Last: failed.*HTTP 500/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Travel policy' })).toHaveAttribute(
      'href',
      '/artifacts/art-1',
    )
    expect(screen.getByRole('link', { name: 'Back to Settings' })).toHaveAttribute(
      'href',
      '/settings/notifications',
    )
  })

  it('says why an agent channel cannot run and when nothing is watched', async () => {
    mount({
      'GET /api/me/artifact-watch-channels': () =>
        json(channelsBody({ data: [AGENT_CHANNEL], agent_runs_available: false })),
      'GET /api/me/artifact-watches': () => json({ data: [] }),
    })
    expect(await screen.findByText(/chat is turned off on this instance/)).toBeInTheDocument()
    expect(await screen.findByText(/You are not following any artifact/)).toBeInTheDocument()
  })

  it('tests, pauses and removes a channel, and stops a watch', async () => {
    const user = userEvent.setup()
    mount({
      'POST /api/me/artifact-watch-channels/ch-url/test': () =>
        json({ ok: true, status_code: 204, duration_ms: 12 }),
      'PATCH /api/me/artifact-watch-channels/ch-agent': () => json(AGENT_CHANNEL),
      'DELETE /api/me/artifact-watch-channels/ch-url': () => new Response(null, { status: 204 }),
      'DELETE /api/artifacts/art-1/watches/w1': () => new Response(null, { status: 204 }),
    })
    const urlRow = (await screen.findByText(/^My URL/)).closest('.list-row')
    if (!(urlRow instanceof HTMLElement)) throw new Error('no URL channel row')
    await user.click(within(urlRow).getByRole('button', { name: 'Test' }))
    expect(await screen.findByText('Delivered — HTTP 204 in 12 ms')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'PATCH',
        path: '/api/me/artifact-watch-channels/ch-agent',
        body: { active: false },
      }),
    )

    await user.click(within(urlRow).getByRole('button', { name: 'Remove' }))
    const dialog = await screen.findByRole('dialog', { name: 'Remove this channel?' })
    await user.click(within(dialog).getByRole('button', { name: 'Remove' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/ch-url'))).toBe(true),
    )

    await user.click(screen.getByRole('button', { name: 'Stop following' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/artifacts/art-1/watches/w1')).toBe(true),
    )
  })

  it('creates a URL channel and shows its signing secret once', async () => {
    const user = userEvent.setup()
    mount({
      'GET /api/v1/agents': () => json({ data: [] }),
      'POST /api/me/artifact-watch-channels': () =>
        json({ ...URL_CHANNEL, id: 'ch-new', secret: 'whsec_once' }, 201),
    })
    await user.click(await screen.findByRole('radio', { name: /A URL/ }))
    await user.type(screen.getByLabelText('Receiver URL'), 'https://example.com/in')
    await user.click(screen.getByRole('button', { name: 'Create channel' }))
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({
          method: 'POST',
          path: '/api/me/artifact-watch-channels',
          body: expect.objectContaining({ target_kind: 'url', url: 'https://example.com/in' }),
        }),
      ),
    )
    expect(await screen.findByText('whsec_once')).toBeInTheDocument()
  })

  it('edits a URL channel behind the switch, re-asks for its header, then offers a test', async () => {
    const user = userEvent.setup()
    const withHeader = { ...URL_CHANNEL, auth_header_name: 'Authorization', auth_header_set: true }
    mount(
      {
        'GET /api/me/artifact-watch-channels': () =>
          json(channelsBody({ data: [AGENT_CHANNEL, withHeader] })),
        'PATCH /api/me/artifact-watch-channels/ch-url': () => json(withHeader),
        'POST /api/me/artifact-watch-channels/ch-url/test': () =>
          json({ ok: true, status_code: 204, duration_ms: 9 }),
      },
      PAGE,
      true,
    )
    await rowAction(user, 'My URL', 'Edit')
    const dialog = await screen.findByRole('dialog', { name: 'Edit My URL' })
    const url = within(dialog).getByRole('textbox', { name: 'Receiver URL' })
    await user.clear(url)
    await user.type(url, 'https://hooks.example.com/moved')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(calls.filter((c) => c.method === 'PATCH')).toHaveLength(0)

    await user.click(within(dialog).getByRole('radio', { name: 'Remove it' }))
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'PATCH',
        path: '/api/me/artifact-watch-channels/ch-url',
        body: { url: 'https://hooks.example.com/moved', auth_header: null },
      }),
    )
    const saved = await screen.findByRole('dialog', { name: 'Channel saved' })
    await user.click(within(saved).getByRole('button', { name: 'Send test' }))
    expect(await within(saved).findByText('Delivered — HTTP 204 in 9 ms')).toBeInTheDocument()
  })

  it('keeps the row buttons and offers no Edit while channel editing is off', async () => {
    mount()
    const urlRow = (await screen.findByText(/^My URL/)).closest('.list-row')
    if (!(urlRow instanceof HTMLElement)) throw new Error('no URL channel row')
    expect(within(urlRow).getByRole('button', { name: 'Test' })).toBeInTheDocument()
    expect(within(urlRow).queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Actions for My URL' })).not.toBeInTheDocument()
  })

  it('links back to Artifacts in the new look when opened from there', async () => {
    document.documentElement.dataset.look = 'next'
    mount({}, `${PAGE}?from=artifacts`)
    expect(await screen.findByRole('link', { name: 'Artifacts' })).toHaveAttribute(
      'href',
      '/artifacts',
    )
  })
})
