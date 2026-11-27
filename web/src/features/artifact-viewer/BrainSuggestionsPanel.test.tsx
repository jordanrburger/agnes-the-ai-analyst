import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { BrainSuggestionsPanel } from './BrainSuggestionsPanel'

vi.mock('../../patterns/toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

type Row = Record<string, unknown>

let rows: Row[]
let listed: number
let asked: string[]
let decided: { id: string; body: unknown }[]
let answer: { status: number; body: unknown } | null

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const VERIFIED = {
  status: 'verified',
  reason: 'lift',
  baseline_rate: 0,
  candidate_rate: 1,
  finished_at: '2026-11-24T10:00:00Z',
  worse_from: null,
}

const UPDATE: Row = {
  proposal_id: 'p1',
  item_id: 'mem_1',
  action: 'update',
  proposed_statement: 'Revenue is booked quarterly.',
  current_statement: 'Revenue is booked monthly.',
  check_state: 'verified',
  evaluation: VERIFIED,
  needs_person: null,
}

beforeEach(() => {
  rows = []
  listed = 0
  asked = []
  decided = []
  answer = null
  vi.mocked(toast.success).mockClear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    if (req.method === 'GET' && path.endsWith('/suggestions')) asked.push(path)
    if (req.method === 'GET' && path === '/api/brain-pages/pages/art_1/suggestions') {
      listed += 1
      return json({ suggestions: rows })
    }
    const decision = /^\/api\/memory\/proposals\/([^/]+)$/.exec(path)
    if (req.method === 'PATCH' && decision) {
      decided.push({ id: decision[1]!, body: await req.json() })
      if (answer) return json(answer.body, answer.status)
      return json({ proposal: { id: decision[1] }, item: null })
    }
    return json({ detail: `unhandled ${req.method} ${path}` }, 500)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function mount() {
  return render(
    <QueryClientProvider
      client={
        new QueryClient({
          defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        })
      }
    >
      <BrainSuggestionsPanel
        api={createApiClient('csrf-test', 'http://localhost')}
        artifactId="art_1"
      />
    </QueryClientProvider>,
  )
}

const accept = (name = 'Revenue is booked quarterly.') =>
  screen.findByRole('button', { name: `Accept: ${name}` })
const reject = (name = 'Revenue is booked quarterly.') =>
  screen.findByRole('button', { name: `Reject: ${name}` })

describe('BrainSuggestionsPanel', () => {
  it('asks suggestions by artifact id', async () => {
    rows = [UPDATE]
    mount()
    expect(await screen.findByText('Revenue is booked quarterly.')).toBeInTheDocument()
    expect(asked).toEqual(['/api/brain-pages/pages/art_1/suggestions'])
  })

  it('renders nothing when no suggestion waits for the viewer', async () => {
    const { container } = mount()
    await waitFor(() => expect(listed).toBe(1))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the current and the suggested statement with the check word Review uses', async () => {
    rows = [
      UPDATE,
      {
        ...UPDATE,
        proposal_id: 'p2',
        proposed_statement: 'Refunds close in 30 days.',
        check_state: 'unverified',
        evaluation: { ...VERIFIED, status: 'unverified', reason: 'no_lift' },
      },
    ]
    mount()
    expect(await screen.findAllByText('Revenue is booked monthly.')).toHaveLength(2)
    expect(screen.getByText('Revenue is booked quarterly.')).toBeInTheDocument()
    expect(screen.getByText('Verified')).toBeInTheDocument()
    expect(screen.getByText('No clear gain: not enough gain to pass')).toBeInTheDocument()
    expect(await accept()).toBeInTheDocument()
    expect(await reject('Refunds close in 30 days.')).toBeInTheDocument()
  })

  it('stacks each label above its statement so prose keeps the narrow panel width', async () => {
    rows = [UPDATE]
    const { container } = mount()
    await screen.findByText('Revenue is booked monthly.')
    const lists = container.querySelectorAll('dl.pattern-facts')
    expect(lists).toHaveLength(1)
    expect(lists[0]).toHaveAttribute('data-layout', 'stacked')
  })

  it('accepts only from the confirm, against the wording shown, then drops the row and confirms', async () => {
    rows = [UPDATE, { ...UPDATE, proposal_id: 'p2', proposed_statement: 'VAT is added.' }]
    const user = userEvent.setup()
    mount()
    await user.click(await accept())
    const dialog = await screen.findByRole('dialog', { name: 'Accept this suggested change?' })
    expect(decided).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Accept' }))
    await waitFor(() =>
      expect(decided).toEqual([
        {
          id: 'p1',
          body: { decision: 'approve', expected_statement: 'Revenue is booked quarterly.' },
        },
      ]),
    )
    await waitFor(() =>
      expect(screen.queryByText('Revenue is booked quarterly.')).not.toBeInTheDocument(),
    )
    expect(screen.getByText('VAT is added.')).toBeInTheDocument()
    expect(toast.success).toHaveBeenCalledWith('Suggested change accepted')
  })

  it('accepts a retirement without an expected statement', async () => {
    rows = [{ ...UPDATE, action: 'retire', proposed_statement: 'Revenue is booked monthly.' }]
    const user = userEvent.setup()
    mount()
    await user.click(await accept('Revenue is booked monthly.'))
    const dialog = await screen.findByRole('dialog', { name: 'Accept this suggested change?' })
    await user.click(within(dialog).getByRole('button', { name: 'Accept' }))
    await waitFor(() => expect(decided).toEqual([{ id: 'p1', body: { decision: 'approve' } }]))
  })

  it('rejects only from the confirm', async () => {
    rows = [UPDATE]
    const user = userEvent.setup()
    mount()
    await user.click(await reject())
    const dialog = await screen.findByRole('dialog', { name: 'Reject this proposal?' })
    expect(decided).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Reject' }))
    await waitFor(() => expect(decided).toEqual([{ id: 'p1', body: { decision: 'reject' } }]))
    expect(toast.success).toHaveBeenCalledWith('Suggested change rejected')
  })

  it('keeps the row and says why when the statement changed meanwhile', async () => {
    rows = [UPDATE]
    answer = { status: 409, body: { detail: { error: 'statement_changed' } } }
    const user = userEvent.setup()
    mount()
    await user.click(await accept())
    const dialog = await screen.findByRole('dialog', { name: 'Accept this suggested change?' })
    await user.click(within(dialog).getByRole('button', { name: 'Accept' }))
    expect(
      await screen.findByText(
        'Someone edited this suggestion meanwhile. Reload the page and decide on the current wording.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('Revenue is booked quarterly.')).toBeInTheDocument()
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('sends a retired target to Review', async () => {
    rows = [UPDATE]
    answer = { status: 409, body: { detail: { error: 'target_not_active' } } }
    const user = userEvent.setup()
    mount()
    await user.click(await accept())
    const dialog = await screen.findByRole('dialog', { name: 'Accept this suggested change?' })
    await user.click(within(dialog).getByRole('button', { name: 'Accept' }))
    expect(await screen.findByRole('link', { name: 'Open in Review' })).toHaveAttribute(
      'href',
      '/admin/improvement/proposals/p1',
    )
  })
})
