import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import { AI_OFF_REASON, DecisionsBody } from '../DecisionsPanel'
import { NotificationsSection } from './OtherSections'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const client = () => createApiClient('', 'http://localhost')

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (pathname === '/api/artifacts/p1/webhooks')
      return json({
        data: [{ id: 'h1', url: 'https://hooks.example/agnes', events: ['version'], active: true }],
      })
    if (pathname === '/api/artifacts/p1/watches')
      return json({
        scope: 'mine',
        data: [
          {
            id: 'w1',
            target_kind: 'agent',
            channel_name: 'Artifact watcher',
            agent_slug: 'artifact-watcher',
            deliver_to: 'agnes',
            digest_minutes: 60,
            events: ['version'],
          },
        ],
      })
    if (pathname === '/api/artifacts/p1/decisions') return json({ data: [] })
    return json({ detail: 'not stubbed' }, 404)
  })
})

afterEach(() => vi.unstubAllGlobals())

function wrap(node: ReactNode) {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {node}
    </QueryClientProvider>,
  )
}

describe('Automations', () => {
  it('offers the auth header, how to verify, and where an agent watch goes', async () => {
    const user = userEvent.setup()
    wrap(<NotificationsSection api={client()} id="p1" title="Q3" manager trashed={false} />)
    expect(await screen.findByText('https://hooks.example/agnes')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Add webhook' }))
    expect(screen.getByLabelText('Auth header name (optional)')).toBeTruthy()
    expect(screen.getByLabelText('Auth header value')).toBeTruthy()
    expect(screen.getByText(/Artifact watcher → Agnes, hourly/)).toBeTruthy()
    await user.click(
      screen.getByRole('button', { name: 'Actions for https://hooks.example/agnes' }),
    )
    await user.click(await screen.findByRole('menuitem', { name: 'How to verify' }))
    expect(await screen.findByText('How to verify a delivery')).toBeTruthy()
  })
})

describe('Decisions without AI', () => {
  it('shows Suggest turned off with the reason', async () => {
    wrap(
      <DecisionsBody
        ctx={{
          api: client(),
          id: 'p1',
          canWrite: true,
          aiAvailable: false,
          versions: [1, 2],
          head: 2,
        }}
      />,
    )
    const button = await screen.findByRole('button', { name: /Suggest from comments/ })
    expect(
      button.getAttribute('aria-disabled') === 'true' || (button as HTMLButtonElement).disabled,
    ).toBe(true)
    await userEvent.setup().hover(button)
    expect((await screen.findAllByText(AI_OFF_REASON)).length).toBeGreaterThan(0)
  })
})
