import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { onDockOpen } from './dock'
import { HandRequestStep, isHandRequestTool } from './HandRequestStep'

const computer = (fields: object) => ({
  id: 'c1',
  name: 'My computer',
  status: 'running',
  is_default: true,
  browser: true,
  held: false,
  hand_request: null,
  ...fields,
})

const OPEN = { hand_request: { reason: 'Sign in', requested_at: 'r1' } }

function show(fields: object) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      return new Response(
        JSON.stringify(computer(url.endsWith('/take-control') ? { held: true } : fields)),
        { status: 200 },
      )
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <HandRequestStep args={{ computer_id: 'c1', reason: 'Sign in' }} />
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  window.sessionStorage.clear()
})

describe('HandRequestStep', () => {
  it('knows the tool by its bare name', () => {
    expect(isHandRequestTool('mcp__agnes-foundation__computer_request_person')).toBe(true)
    expect(isHandRequestTool('Bash')).toBe(false)
  })

  it('offers an enabled Take control that takes control and opens the dock', async () => {
    const opened: string[] = []
    const stop = onDockOpen((id) => opened.push(id))
    const calls = show(OPEN)
    const take = await screen.findByRole('button', { name: /take control/i })
    expect(take).toBeEnabled()
    await userEvent.click(take)
    await waitFor(() => expect(calls.some((call) => call.endsWith('/take-control'))).toBe(true))
    await waitFor(() => expect(opened).toEqual(['c1']))
    stop()
  })

  it('hides the actions once the owner took control', async () => {
    const calls = show({ held: true })
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull())
    expect(screen.getByText(/took control/i)).toBeInTheDocument()
  })

  it('hides the actions once the request is gone', async () => {
    const calls = show({})
    await waitFor(() => expect(calls.length).toBeGreaterThan(0))
    await waitFor(() => expect(screen.getByText(/handed back/i)).toBeInTheDocument())
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('stops offering the action after Not now', async () => {
    show(OPEN)
    await userEvent.click(await screen.findByRole('button', { name: /not now/i }))
    expect(screen.queryByRole('button', { name: /take control/i })).toBeNull()
  })
})
