import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { OpenReports } from './OpenReports'

vi.mock('../../patterns/toast', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

let reports: unknown[]
let resolved: string[]

beforeEach(() => {
  reports = []
  resolved = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    if (url.pathname === '/api/knowledge/reports/open') {
      expect(url.searchParams.get('target_type')).toBe('decision')
      return json({ reports })
    }
    const match = url.pathname.match(/^\/api\/knowledge\/reports\/(.+)\/resolution$/)
    if (match && req.method === 'POST') {
      resolved.push(match[1]!)
      reports = []
      return json({ resolved: true })
    }
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <OpenReports
        api={createApiClient('csrf', 'http://localhost')}
        target={{ type: 'decision', id: 'd1', name: 'Travel policy' }}
      />
    </QueryClientProvider>,
  )
}

describe('OpenReports', () => {
  it('shows nothing when no report waits on the viewer', async () => {
    mount()
    await waitFor(() => expect(screen.queryByText('Waiting on you')).toBeNull())
  })

  it('shows each open report with who, what and the note, and resolves it', async () => {
    reports = [
      {
        report_id: 'abc',
        reporter_name: 'Nora Lind',
        intent: 'wrong',
        note: 'Six hours is too short.',
        created_at: '2026-10-30T09:00:00Z',
      },
    ]
    mount()
    expect(await screen.findByText('Waiting on you')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Someone reported a problem with this. Fix it, then mark the report resolved.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Nora Lind')).toBeInTheDocument()
    expect(screen.getByText(/Says it is wrong/)).toBeInTheDocument()
    expect(screen.getByText('“Six hours is too short.”')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Mark resolved' }))
    await waitFor(() => expect(resolved).toEqual(['abc']))
    await waitFor(() => expect(screen.queryByText('Waiting on you')).toBeNull())
  })
})
