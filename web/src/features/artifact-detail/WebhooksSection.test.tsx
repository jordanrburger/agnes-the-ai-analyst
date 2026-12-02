import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { toastShown } from '../../test-toasts'
import { artifactDetailApi } from './api'
import { WebhooksSection } from './WebhooksSection'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const URL_CHANNEL = {
  id: 'ch-url',
  name: 'Ops hook',
  target_kind: 'url',
  url: 'https://example.com/h',
  digest_minutes: 0,
}

const URL_WATCH = {
  id: 'w-url',
  artifact_id: 'a1',
  channel_id: 'ch-url',
  channel_name: 'Ops hook',
  target_kind: 'url',
  events: ['version', 'comment'],
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function mount(
  watches: unknown[] = [],
  channels: unknown[] = [],
  events: { finalEventsEnabled?: boolean; statusEventsEnabled?: boolean } = {},
) {
  handlers.set('GET /api/artifacts/a1/webhooks', () => json({ data: [] }))
  handlers.set('GET /api/artifacts/a1/watches', () => json({ data: watches }))
  handlers.set('GET /api/me/artifact-watch-channels', () =>
    json({
      data: channels,
      default_channel_id: null,
      surfaces: { agnes: true, telegram: false, slack: false },
      surface_status: { agnes: 'ready' },
      agent_runs_available: true,
      max_channels: 20,
    }),
  )
  handlers.set('GET /api/v1/agents', () => json({ data: [] }))
  const apiClient = createApiClient('csrf-test', 'http://localhost')
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <WebhooksSection
        client={artifactDetailApi(apiClient)}
        apiClient={apiClient}
        artifact={{ id: 'a1', title: 'Quarterly review' }}
        trashed={false}
        agentProfiles
        {...events}
      />
    </QueryClientProvider>,
  )
}

describe('WebhooksSection', () => {
  it('offers no Expiry or Marked as final event while Draft/Final is off', async () => {
    mount([{ ...URL_WATCH, events: ['version', 'expiry'] }], [], {
      finalEventsEnabled: true,
      statusEventsEnabled: false,
    })
    expect(await screen.findByRole('checkbox', { name: /^New version/ })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /^Expiry/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /^Marked as final/ })).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Remove' })).toBeInTheDocument()
    expect(screen.queryByText(/Expiry/)).not.toBeInTheDocument()
  })

  it('offers Expiry and Marked as final while Draft/Final is on', async () => {
    mount([], [], { finalEventsEnabled: true })
    expect(await screen.findByRole('checkbox', { name: /^Expiry/ })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /^Marked as final/ })).toBeInTheDocument()
  })

  it('watches through a saved URL channel from the owner section and says so in URL words', async () => {
    const user = userEvent.setup()
    mount([], [URL_CHANNEL])
    const watches: unknown[] = []
    handlers.set('POST /api/artifacts/a1/watches', async (req) => {
      watches.push(await req.json())
      return json({ id: 'w-new', channel_id: 'ch-url', target_kind: 'url' }, 201)
    })
    await user.click(await screen.findByRole('button', { name: 'Use a saved watch channel' }))
    const submit = await screen.findByRole('button', { name: 'Watch this artifact' })
    await waitFor(() => expect(submit).not.toHaveAttribute('aria-disabled', 'true'))
    await user.click(submit)
    await toastShown('Changes to this artifact now go to your URL', 'success')
    expect(watches).toEqual([{ channel: 'ch-url', events: ['version', 'comment'] }])
  })

  it('asks about the URL, not the agent, when removing a URL watch', async () => {
    const user = userEvent.setup()
    mount([URL_WATCH])
    await user.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Stop sending to this URL?')).toBeVisible()
  })
})
