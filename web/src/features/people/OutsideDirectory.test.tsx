import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { OutsideDirectory } from './OutsideDirectory'

const INSIDE = 2200
const TOTAL = INSIDE + 1

function person(index: number) {
  const outside = index === INSIDE
  return {
    kind: 'person',
    key: outside ? 'zoe@x.test' : `p${index}@x.test`,
    name: outside ? 'Zoe Outside' : `Person ${index}`,
    email: outside ? 'zoe@x.test' : `p${index}@x.test`,
    user_id: `u${index}`,
    in_directory: !outside,
    title: null,
    unit: null,
    unit_path: null,
    manager: null,
    accountable: null,
    under: null,
    responsibilities: [],
    matched_responsibility: null,
    agent_count: 0,
    agent: null,
    status: 'active',
  }
}

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async (path: string) => {
    const params = new URL(path, 'http://x.test').searchParams
    const limit = Number(params.get('limit'))
    const offset = Number(params.get('cursor') ?? 0)
    const end = Math.min(offset + limit, TOTAL)
    const body = {
      data: Array.from({ length: end - offset }, (_, i) => person(offset + i)),
      has_more: end < TOTAL,
      next_cursor: end < TOTAL ? String(end) : null,
      total: TOTAL,
      directory_empty: false,
      view_unavailable: null,
    }
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }),
}))

describe('Not in the directory', () => {
  it('lists an account that sorts after the first 2,000 people instead of saying everyone is in', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <OutsideDirectory />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Zoe Outside', {}, { timeout: 5000 })).toBeTruthy()
    expect(screen.queryByText('Everyone with an account is in the directory.')).toBeNull()
  })
})
