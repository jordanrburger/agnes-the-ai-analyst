import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { artifactDetailApi } from './api'
import { WebhooksSection } from './WebhooksSection'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: Object.assign(vi.fn(), {
    success: vi.fn(),
    error: vi.fn(),
    warning: vi.fn(),
    info: vi.fn(),
  }),
}))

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
  vi.mocked(toast.success).mockClear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function mount(watches: unknown[] = [], channels: unknown[] = []) {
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
      />
    </QueryClientProvider>,
  )
}

describe('WebhooksSection', () => {
  it('offers a saved watch channel by name, not as "Send to my agent"', async () => {
    mount()
    expect(await screen.findByRole('button', { name: 'Use a saved channel' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Send to my agent' })).toBeNull()
  })

  it('asks about the URL, not the agent, when removing a URL watch', async () => {
    const user = userEvent.setup()
    mount([URL_WATCH])
    await user.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Stop sending to this URL?')).toBeVisible()
    expect(screen.queryByText('Stop sending to your agent?')).toBeNull()
  })

  it('confirms a watch through a URL channel in URL words', async () => {
    const user = userEvent.setup()
    mount([], [URL_CHANNEL])
    handlers.set('POST /api/artifacts/a1/watches', () => json({ id: 'w-new' }, 201))
    handlers.set('PATCH /api/me/artifact-watch-channels/ch-url', () => json({ id: 'ch-url' }))
    await user.click(await screen.findByRole('button', { name: 'Use a saved channel' }))
    const submit = await screen.findByRole('button', { name: 'Watch this artifact' })
    await waitFor(() => expect(submit).not.toHaveAttribute('aria-disabled', 'true'))
    await user.click(submit)
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith('Changes to this artifact now go to your URL'),
    )
  })
})
