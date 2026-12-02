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

function channelsResponse(
  data: unknown[] = [],
  defaultId: string | null = null,
  managerEvents = false,
) {
  return json({ data, default_channel_id: defaultId, manager_events: managerEvents, ...SURFACES })
}

function mount(overrides: Record<string, Handler> = {}, canManage = false, quick = false) {
  handlers.set('GET /api/me/artifact-watch-channels', () => channelsResponse())
  handlers.set('GET /api/v1/agents', () => json({ data: [], has_more: false }))
  handlers.set('GET /api/artifacts/a1/watches', () => json({ data: [] }))
  handlers.set('POST /api/artifacts/a1/watches', () =>
    json(
      {
        id: 'w1',
        artifact_id: 'a1',
        channel_id: 'ch-new',
        target_kind: 'url',
        events: ['version', 'comment'],
      },
      201,
    ),
  )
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
        agentProfiles
        canManage={canManage}
        quick={quick}
        onWatched={onWatched}
      />
    </QueryClientProvider>,
  )
  return { onWatched, onOpenChange }
}

const sent = (method: string, path: string) =>
  requests.filter((r) => r.method === method && r.path === path)

const defaultChanges = () => requests.filter((r) => r.method === 'PATCH')

const EXISTING = {
  id: 'ch-1',
  name: 'Ops hook',
  target_kind: 'url',
  url: 'https://example.com/h',
  digest_minutes: 60,
}

const AGENT = {
  id: 'ch-2',
  name: 'Artifact watcher',
  target_kind: 'agent',
  agent_slug: 'artifact-watcher',
  deliver_to: 'agnes',
  digest_minutes: 0,
}

describe('WatchChannelDialog', () => {
  it('offers Google Chat only while it is on, and says why it cannot be picked', async () => {
    const withGoogleChat = (state: string) => () =>
      json({
        data: [],
        default_channel_id: null,
        manager_events: false,
        ...SURFACES,
        surfaces: { ...SURFACES.surfaces, google_chat: state === 'ready' },
        surface_status: { ...SURFACES.surface_status, google_chat: state },
      })
    mount()
    await screen.findByRole('radio', { name: /^Agnes/ })
    expect(screen.queryByRole('radio', { name: /Google Chat/ })).toBeNull()
    cleanup()

    mount({ 'GET /api/me/artifact-watch-channels': withGoogleChat('not_reachable') })
    const unreachable = await screen.findByRole('radio', { name: /Google Chat/ })
    expect(unreachable).toBeDisabled()
    expect(screen.getByText(/can't reach you in Google Chat/)).toBeInTheDocument()
    cleanup()

    mount({ 'GET /api/me/artifact-watch-channels': withGoogleChat('ready') })
    expect(await screen.findByRole('radio', { name: /Google Chat/ })).toBeEnabled()
  })

  it('creates a first URL channel and watches through it, the server making it the default', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'POST /api/me/artifact-watch-channels': () =>
        json(
          {
            id: 'ch-new',
            name: 'My URL',
            target_kind: 'url',
            is_default: true,
            secret: 'whsec_abc123',
          },
          201,
        ),
    })
    await user.click(await screen.findByRole('radio', { name: /A URL/ }))
    await user.type(
      screen.getByRole('textbox', { name: 'Receiver URL' }),
      'https://example.com/hooks/agnes',
    )
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith('ch-new', true, ['version', 'comment'], 'url'),
    )
    expect(sent('POST', '/api/me/artifact-watch-channels')[0]?.body).toMatchObject({
      target_kind: 'url',
      url: 'https://example.com/hooks/agnes',
    })
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-new',
      events: ['version', 'comment'],
    })
    expect(defaultChanges()).toHaveLength(0)
  })

  it('reuses an existing channel without creating one', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING]),
    })
    await user.click(await screen.findByRole('checkbox', { name: /New comment/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() => expect(onWatched).toHaveBeenCalledWith('ch-1', false, ['version'], 'url'))
    expect(sent('POST', '/api/me/artifact-watch-channels')).toHaveLength(0)
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-1',
      events: ['version'],
    })
  })

  it('names URL channels in the picker and its list, and shows the picked URL beneath', async () => {
    const user = userEvent.setup()
    const url = `https://script.example.com/macros/s/${'x'.repeat(80)}/exec`
    const other = `https://hooks.example.com/${'y'.repeat(80)}`
    const second = { ...EXISTING, id: 'ch-2', name: `${EXISTING.name} 2`, url: other }
    mount({
      'GET /api/me/artifact-watch-channels': () =>
        channelsResponse([{ ...EXISTING, url }, second], EXISTING.id),
    })
    const picker = await screen.findByRole('combobox', { name: 'Where changes go' })
    await waitFor(() => expect(picker).toHaveTextContent(EXISTING.name))
    expect(picker).not.toHaveTextContent(url)
    expect(picker).toHaveAccessibleDescription(expect.stringContaining(url))
    await user.click(picker)
    const options = await screen.findAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual(
      expect.arrayContaining([expect.stringContaining(second.name)]),
    )
    for (const option of options) {
      expect(option).not.toHaveTextContent(url)
      expect(option).not.toHaveTextContent(other)
    }
  })

  it('reports nothing as watched when the server refuses the watch', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING], 'ch-1'),
      'POST /api/artifacts/a1/watches': () =>
        json({ detail: { error: 'watch_exists', message: 'Already watched' } }, 409),
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Watch this artifact' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() => expect(sent('POST', '/api/artifacts/a1/watches')).toHaveLength(1))
    expect(onWatched).not.toHaveBeenCalled()
    expect(defaultChanges()).toHaveLength(0)
  })

  it('starts on a channel this artifact does not use yet', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING, AGENT], 'ch-1'),
      'GET /api/artifacts/a1/watches': () => json({ data: [{ id: 'w0', channel_id: 'ch-1' }] }),
      'POST /api/artifacts/a1/watches': () =>
        json({ id: 'w1', channel_id: 'ch-2', target_kind: 'agent', events: ['version'] }, 201),
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Watch this artifact' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    await user.click(screen.getByRole('combobox', { name: 'Where changes go' }))
    expect(await screen.findByRole('option', { name: /Ops hook/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith('ch-2', false, ['version', 'comment'], 'agent'),
    )
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-2',
      events: ['version', 'comment'],
    })
  })

  it('holds the choice until it knows which channels the artifact already uses', async () => {
    const user = userEvent.setup()
    let lookupFails = true
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING, AGENT], 'ch-1'),
      'GET /api/artifacts/a1/watches': () =>
        lookupFails
          ? json({ detail: 'boom' }, 500)
          : json({ data: [{ id: 'w0', channel_id: 'ch-1' }] }),
      'POST /api/artifacts/a1/watches': () =>
        json({ id: 'w1', channel_id: 'ch-2', target_kind: 'agent', events: ['version'] }, 201),
    })
    const retry = await screen.findByRole('button', { name: 'Try again' })
    expect(screen.getByRole('combobox', { name: 'Where changes go' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    expect(sent('POST', '/api/artifacts/a1/watches')).toHaveLength(0)
    lookupFails = false
    await user.click(retry)
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: 'Where changes go' })).toBeEnabled(),
    )
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() =>
      expect(sent('POST', '/api/artifacts/a1/watches').map((r) => r.body)).toEqual([
        { channel: 'ch-2', events: ['version', 'comment'] },
      ]),
    )
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith('ch-2', false, ['version', 'comment'], 'agent'),
    )
  })

  it('starts on a new channel when every saved one already watches this artifact', async () => {
    mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING], 'ch-1'),
      'GET /api/artifacts/a1/watches': () => json({ data: [{ id: 'w0', channel_id: 'ch-1' }] }),
    })
    expect(await screen.findByRole('radio', { name: /A URL/ })).toBeVisible()
  })

  it('leaves the default channel alone when watching through another one', async () => {
    const user = userEvent.setup()
    const { onWatched } = mount({
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING, AGENT], 'ch-1'),
      'POST /api/artifacts/a1/watches': () =>
        json({ id: 'w1', channel_id: 'ch-2', target_kind: 'agent', events: ['version'] }, 201),
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Watch this artifact' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    await user.click(screen.getByRole('combobox', { name: 'Where changes go' }))
    await user.click(await screen.findByRole('option', { name: /Artifact watcher/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith('ch-2', false, ['version', 'comment'], 'agent'),
    )
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-2',
      events: ['version', 'comment'],
    })
    expect(defaultChanges()).toHaveLength(0)
  })

  it('offers Read and Expiry only to someone who manages the artifact', async () => {
    const user = userEvent.setup()
    const withSwitch = {
      'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING], null, true),
    }
    mount(withSwitch)
    await screen.findByRole('checkbox', { name: /New comment/ })
    expect(screen.queryByRole('checkbox', { name: /Read/ })).toBeNull()
    cleanup()

    const { onWatched } = mount(withSwitch, true)
    await user.click(await screen.findByRole('checkbox', { name: /Read/ }))
    await user.click(screen.getByRole('checkbox', { name: /Expiry/ }))
    await user.click(screen.getByRole('button', { name: 'Watch this artifact' }))
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith(
        'ch-1',
        false,
        ['version', 'comment', 'read', 'expiry'],
        'url',
      ),
    )
  })

  it('asks one question in the short form and makes the channel the default', async () => {
    const user = userEvent.setup()
    handlers.set('PATCH /api/me/artifact-watch-channels/ch-1', () =>
      json({ ...EXISTING, is_default: true }),
    )
    const { onWatched } = mount(
      { 'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING]) },
      false,
      true,
    )
    expect(await screen.findByText('Tell me when this changes?')).toBeTruthy()
    expect(
      await screen.findByText(
        /New versions and comments are sent to “Ops hook” at https:\/\/example.com\/h/,
      ),
    ).toBeTruthy()
    expect(screen.queryByRole('checkbox', { name: /New comment/ })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Watch' }))
    await waitFor(() =>
      expect(onWatched).toHaveBeenCalledWith('ch-1', true, ['version', 'comment'], 'url'),
    )
    expect(sent('POST', '/api/artifacts/a1/watches')[0]?.body).toEqual({
      channel: 'ch-1',
      events: ['version', 'comment'],
    })
  })

  it('opens the full form under More options in the short form', async () => {
    const user = userEvent.setup()
    mount(
      { 'GET /api/me/artifact-watch-channels': () => channelsResponse([EXISTING]) },
      false,
      true,
    )
    await user.click(await screen.findByRole('button', { name: 'More options' }))
    expect(await screen.findByRole('checkbox', { name: /New comment/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Watch' })).toBeTruthy()
  })
})
