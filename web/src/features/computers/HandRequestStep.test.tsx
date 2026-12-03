import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { askedAt, HandRequestStep, isHandRequestTool } from './HandRequestStep'

const SCREEN = {
  agent_id: 'a1',
  agent_name: 'Shopper',
  session_id: 's1',
  display: ':100',
  view_path:
    '/computers/c1/view/screen-1/agnes-screen.html?path=computers/c1/view/screen-1/websockify',
}

const computer = (fields: object) => ({
  id: 'c1',
  name: 'My computer',
  status: 'running',
  ready: true,
  is_default: true,
  browser: true,
  held: false,
  hand_request: null,
  view_path: '/computers/c1/view/agnes-screen.html?path=computers/c1/view/websockify',
  screens: [SCREEN],
  ...fields,
})

const OPEN = { hand_request: { reason: 'Tick the check', session_id: 's1', requested_at: 'r1' } }

function show(fields: object, result?: unknown) {
  const calls: string[] = []
  let held = false
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}${init?.body ? ` ${String(init.body)}` : ''}`)
      if (url.endsWith('/take-control')) held = true
      const body = held
        ? computer({
            ...fields,
            held: true,
            held_screen: SCREEN,
            hand_request: { ...OPEN.hand_request, on_its_screen: true },
          })
        : computer(fields)
      return new Response(JSON.stringify(body), { status: 200 })
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <HandRequestStep
        args={{ computer_id: 'c1', reason: 'Tick the check' }}
        result={result}
        follow={{ sessionId: 's1', agentId: 'a1' }}
        asker={{ name: 'Shopper', seed: 'a1' }}
      />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('HandRequestStep', () => {
  it('knows the tool by its bare name and reads the request time from its result', () => {
    expect(isHandRequestTool('mcp__agnes-foundation__computer_request_person')).toBe(true)
    expect(isHandRequestTool('Bash')).toBe(false)
    expect(askedAt(JSON.stringify({ hand_request: { requested_at: 'r1' } }))).toBe('r1')
    expect(askedAt([{ type: 'text', text: '{"hand_request":{"requested_at":"r2"}}' }])).toBe('r2')
  })

  it('shows the agent screen in the conversation and takes control of it there', async () => {
    const calls = show(OPEN)
    expect(await screen.findByTitle('Screen of Shopper')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: /take control/i }))
    await waitFor(() =>
      expect(calls.some((call) => call.startsWith('POST /api/v1/computers/c1/take-control'))).toBe(
        true,
      ),
    )
    expect(await screen.findByRole('button', { name: /hand back/i })).toBeInTheDocument()
  })

  it('still offers Hand back when the held agent screen went away', async () => {
    show({
      hand_request: { ...OPEN.hand_request, on_its_screen: true },
      screens: [],
      held: true,
      held_screen: null,
    })
    expect(await screen.findByRole('button', { name: /hand back/i })).toBeInTheDocument()
  })

  it('offers no Hand back while the owner holds their own screen', async () => {
    show({ ...OPEN, held: true, held_screen: null })
    expect(await screen.findByRole('button', { name: /take control/i })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    expect(screen.queryByRole('button', { name: /hand back/i })).toBeNull()
  })

  it('offers no Hand back on the card while another screen is held', async () => {
    show({
      ...OPEN,
      held: true,
      held_screen: { ...SCREEN, agent_id: 'a2', session_id: 's2', display: ':101' },
    })
    const take = await screen.findByRole('button', { name: /take control/i })
    expect(take).toHaveAttribute('aria-disabled', 'true')
    expect(screen.queryByRole('button', { name: /hand back/i })).toBeNull()
  })

  it('keeps an older card folded while its conversation holds the screen for a newer request', async () => {
    show({ ...OPEN, held: true, held_screen: SCREEN }, { hand_request: { requested_at: 'r0' } })
    expect(await screen.findByText(/asked for your hand/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /hand back/i })).toBeNull()
  })

  it('offers to open the page again once the agent browser closed while it waited', async () => {
    const calls = show({ ...OPEN, screens: [] })
    expect(await screen.findByText(/browser closed while it waited/i)).toBeInTheDocument()
    expect(screen.queryByTitle('Screen of Shopper')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /ask shopper to open it again/i }))
    await waitFor(() =>
      expect(calls).toContain(
        'POST /api/v1/computers/c1/hand-back {"note":"","reopen":true,"requested_at":"r1"}',
      ),
    )
  })

  it('holds the place of the latest card while the computer loads, and folds older ones', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise<Response>(() => undefined)),
    )
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const step = (latest: boolean) => (
      <HandRequestStep
        args={{ computer_id: 'c1', reason: 'Tick the check' }}
        asker={{ name: 'Shopper', seed: 'a1' }}
        latest={latest}
      />
    )
    const { rerender } = render(
      <QueryClientProvider client={client}>{step(true)}</QueryClientProvider>,
    )
    expect(screen.getByText('Shopper needs your hand')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /take control/i })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    rerender(<QueryClientProvider client={client}>{step(false)}</QueryClientProvider>)
    expect(screen.getByText(/asked for your hand/i)).toBeInTheDocument()
  })

  it('folds once the screen is handed back', async () => {
    show({})
    expect(await screen.findByText(/asked for your hand/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /take control/i })).toBeNull()
  })

  it('folds an older request when a newer one is open', async () => {
    show(OPEN, { hand_request: { requested_at: 'r0' } })
    expect(await screen.findByText(/asked for your hand/i)).toBeInTheDocument()
  })
})
