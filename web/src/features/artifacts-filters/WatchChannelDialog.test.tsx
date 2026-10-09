import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { WatchChannelDialog } from './WatchChannelDialog'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: { method: string; path: string; body: unknown }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  handlers.clear()
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    const text = await req.clone().text()
    requests.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const SURFACES = {
  surfaces: { agnes: true, telegram: false, slack: true },
  surface_status: { agnes: 'ready', telegram: 'not_linked', slack: 'not_configured' },
  agent_runs_available: true,
  max_channels: 20,
}

function channelsResponse(data: unknown[] = [], defaultId: string | null = null) {
  return json({ data, default_channel_id: defaultId, ...SURFACES })
}

function mount(overrides: Record<string, Handler> = {}) {
  handlers.set('GET /api/me/artifact-watch-channels', () => channelsResponse())
  handlers.set('GET /api/v1/agents', () => json({ data: [], has_more: false }))
  handlers.set('POST /api/artifacts/a1/watches', () =>
    json(
      { id: 'w1', artifact_id: 'a1', channel_id: 'ch-new', events: ['version', 'comment'] },
      201,
    ),
  )
  handlers.set('PATCH /api/me/artifact-watch-channels/ch-new', () => json({ id: 'ch-new' }))
  for (const [key, handler] of Object.entries(overrides)) handlers.set(key, handler)
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const onWatched = vi.fn()
  const onOpenChange = vi.fn()
  render(
    <QueryClientProvider client={queryClient}>
      <WatchChannelDialog
        open
        onOpenChange={onOpenChange}
        client={createApiClient('csrf-test', 'http://localhost')}
        artifact={{ id: 'a1', title: 'Quarterly review' }}
        onWatched={onWatched}
      />
    </QueryClientProvider>,
  )
  return { onWatched, onOpenChange }
}

const sent = (method: string, path: string) =>
  requests.filter((r) => r.method === method && r.path === path)

describe('WatchChannelDialog', () => {
  it('creates a watcher agent, an agent channel, the watch, and makes it the default', async () => {
    const user = userEvent.setup()
    let agents: unknown[] = []
    const { onWatched, onOpenChange } = mount({
      'GET /api/v1/agents': () => json({ data: agents }),
      'POST /api/v1/agents': () => {
        agents = [
          { id: 'ag-1', name: 'Artifact watcher', slug: 'artifact-watcher', status: 'ready' },
        ]
        return json({ id: 'ag-1', name: 'Artifact watcher' }, 201)
      },
      'POST /api/me/artifact-watch-channels': () =>
        json({ id: 'ch-new', name: 'Artifact watcher', target_kind: 'agent' }, 201),
    })

    expect(
      await screen.findByText(/Quarterly review — where should its changes go\?/),
    ).toBeVisible()
    expect(await screen.findByText('Create a watcher agent', { selector: 'p' })).toBeVisible()
    expect(screen.getByText('Connect Telegram in your profile')).toHaveAttribute(
      'href',
      '/me/profile#notifications',
    )
    expect(screen.getByText("Slack isn't set up on this instance.")).toBeVisible()
    expect(screen.getByRole('radio', { name: /Slack/ })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    expect(
      await screen.findByText('Create a watcher agent first, then refresh the list.'),
    ).toBeVisible()
    expect(sent('POST', '/api/me/artifact-watch-channels')).toHaveLength(0)

    await user.click(screen.getByRole('button', { name: 'Create a watcher agent' }))
    expect(await screen.findByText(/Created Artifact watcher and selected it\./)).toBeVisible()
    expect(screen.getByRole('link', { name: /Review it in the agent builder/ })).toHaveAttribute(
      'href',
      '/agents?open=ag-1',
    )
    expect(sent('POST', '/api/v1/agents')[0]?.body).toMatchObject({
      name: 'Artifact watcher',
      status: 'ready',
      tone: 'concise',
    })

    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() => expect(onWatched).toHaveBeenCalledWith('ch-new'))
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(sent('POST', '/api/me/artifact-watch-channels')[0]?.body).toMatchObject({
      name: 'Artifact watcher',
      target_kind: 'agent',
      agent: 'ag-1',
      deliver_to: 'agnes',
      digest_minutes: 15,
      instruction: expect.stringContaining('When an artifact I watch changes'),
    })
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-new',
      events: ['version', 'comment'],
    })
    expect(sent('PATCH', '/api/me/artifact-watch-channels/ch-new')[0]?.body).toEqual({
      is_default: true,
    })
  })

  it('creates a URL channel and shows its signing secret once', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'POST /api/me/artifact-watch-channels': () =>
        json({ id: 'ch-new', name: 'My URL', target_kind: 'url', secret: 'whsec_abc123' }, 201),
    })
    await user.click(await screen.findByRole('radio', { name: /A URL/ }))
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('My URL')

    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    expect(await screen.findByText("Enter the receiver's URL.")).toBeVisible()

    await user.type(
      screen.getByRole('textbox', { name: 'Receiver URL' }),
      'https://example.com/hooks/agnes',
    )
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() => expect(onWatched).toHaveBeenCalledWith('ch-new'))
    expect(sent('POST', '/api/me/artifact-watch-channels')[0]?.body).toMatchObject({
      name: 'My URL',
      target_kind: 'url',
      url: 'https://example.com/hooks/agnes',
    })
    expect(await screen.findByText('Channel created')).toBeVisible()
    expect(screen.getByText('whsec_abc123')).toBeVisible()
    expect(
      screen.getByText('Shown only once. If you lose it, delete the webhook and create it again.'),
    ).toBeVisible()
  })

  it('reuses an existing channel without creating one', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () =>
        channelsResponse([
          {
            id: 'ch-1',
            name: 'Ops hook',
            target_kind: 'url',
            url: 'https://example.com/h',
            digest_minutes: 60,
          },
        ]),
      'POST /api/artifacts/a1/watches': () => json({ id: 'w1' }, 201),
      'PATCH /api/me/artifact-watch-channels/ch-1': () => json({ id: 'ch-1' }),
    })
    expect(
      await screen.findByText('Ops hook — a signed POST to https://example.com/h, hourly'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: /A URL/ })).not.toBeInTheDocument()

    await user.click(screen.getByRole('checkbox', { name: /New comment/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() => expect(onWatched).toHaveBeenCalledWith('ch-1'))
    expect(sent('POST', '/api/me/artifact-watch-channels')).toHaveLength(0)
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-1',
      events: ['version'],
    })
    expect(sent('PATCH', '/api/me/artifact-watch-channels/ch-1')).toHaveLength(1)
  })

  it('needs at least one kind of change and shows the server error', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () =>
        channelsResponse([{ id: 'ch-1', name: 'Ops hook', target_kind: 'url' }], 'ch-1'),
      'POST /api/artifacts/a1/watches': () =>
        json(
          { detail: { error: 'watch_exists', message: 'You already watch this artifact' } },
          409,
        ),
    })
    await screen.findByText(/Ops hook \(default\)/)
    await user.click(screen.getByRole('checkbox', { name: /New version/ }))
    await user.click(screen.getByRole('checkbox', { name: /New comment/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    expect(await screen.findByText('Pick at least one kind of change.')).toBeVisible()

    await user.click(screen.getByRole('checkbox', { name: /New version/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    expect(await screen.findByText('You already watch this artifact')).toBeVisible()
    expect(onWatched).not.toHaveBeenCalled()
    expect(sent('PATCH', '/api/me/artifact-watch-channels/ch-1')).toHaveLength(0)
  })

  it('falls back to a URL when agents are turned off', async () => {
    const user = userEvent.setup()
    mount({ 'GET /api/v1/agents': () => json({ detail: 'Not Found' }, 404) })
    await waitFor(() => expect(screen.getByRole('radio', { name: /A URL/ })).toBeChecked())
    expect(screen.getByRole('textbox', { name: 'Receiver URL' })).toBeVisible()
    await user.click(screen.getByRole('radio', { name: /My agent/ }))
    expect(await screen.findByText('Agents are turned off here')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Create a watcher agent' })).not.toBeInTheDocument()
  })
})
