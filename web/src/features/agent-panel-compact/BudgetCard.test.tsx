import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { Mandate } from '../agent-settings/spendingModel'
import type { CompactPanelApi } from './api'
import { BudgetCard } from './BudgetCard'

const MANDATE = {
  id: 'm1',
  agent_id: 'a1',
  amount_usd: '5',
  created_at: '2026-10-01T00:00:00Z',
  expires_at: '2099-11-30T23:59:59Z',
  funding_user_id: 'u1',
  per_purchase_cap_usd: null,
  period: 'none',
  revision: 3,
  session_id: null,
  status: 'active',
  task: 'Buy weather data',
  settled_usd: '1',
  pending_usd: '0',
} as unknown as Mandate

const ok = (data?: unknown) => ({ data, response: { ok: true, status: 200 } })

function setup({
  rows = [] as Mandate[] | (() => Mandate[]),
  queries = new QueryClient(),
  budgetsFail,
  funding,
  recipient = false,
  wallet = true,
}: {
  rows?: Mandate[] | (() => Mandate[])
  queries?: QueryClient
  budgetsFail?: ApiError
  funding?: { source: 'own' | 'shared' | 'none'; payer_name?: string }
  recipient?: boolean
  wallet?: boolean
} = {}) {
  const client = {
    POST: vi.fn().mockResolvedValue(ok({ ...MANDATE, id: 'm2' })),
    PATCH: vi.fn().mockResolvedValue(ok(MANDATE)),
    DELETE: vi.fn().mockResolvedValue(ok()),
    GET: vi.fn().mockResolvedValue(ok(funding ?? { source: 'none' })),
  }
  const api = {
    client: client as unknown as ApiClient,
    budgets: vi.fn(() =>
      budgetsFail
        ? Promise.reject(budgetsFail)
        : Promise.resolve(typeof rows === 'function' ? rows() : rows),
    ),
  } as unknown as CompactPanelApi
  render(
    <QueryClientProvider client={queries}>
      <BudgetCard api={api} agentId="a1" recipient={recipient} wallet={wallet} />
    </QueryClientProvider>,
  )
  return client
}

describe('BudgetCard', () => {
  it('stays hidden when the wallet is not available to this person', async () => {
    const api = setup({ budgetsFail: new ApiError('no', 404) })
    await waitFor(() => expect(api.GET).not.toHaveBeenCalled())
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByText('Spending')).toBeNull()
  })

  it('offers nothing where the wallet is off, and keeps an existing budget read-only', async () => {
    const off = setup({ wallet: false, recipient: true })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByText('Spending')).toBeNull()
    expect(off.GET).not.toHaveBeenCalled()
    cleanup()
    setup({ wallet: false, rows: [MANDATE] })
    expect(await screen.findByText('Spending')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Revoke' })).toBeNull()
  })

  it('sets a budget when there is none', async () => {
    const client = setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Set a spending budget' }))
    await userEvent.type(screen.getByLabelText('Amount in USD'), '7.5')
    await userEvent.type(screen.getByLabelText('What it is for'), 'Buy weather data')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(client.POST).toHaveBeenCalled())
    expect(client.POST.mock.calls[0]?.[1].body).toMatchObject({
      agent_id: 'a1',
      amount_usd: '7.5',
      period: 'none',
      task: 'Buy weather data',
    })
  })

  it('shows the missing task at its field and sends nothing', async () => {
    const client = setup()
    await userEvent.click(await screen.findByRole('button', { name: 'Set a spending budget' }))
    await userEvent.type(screen.getByLabelText('Amount in USD'), '7.5')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Describe what the budget is for.')).toBeInTheDocument()
    expect(client.POST).not.toHaveBeenCalled()
  })

  it('edits only what changed', async () => {
    const client = setup({ rows: [MANDATE] })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    const amount = screen.getByLabelText('Amount in USD')
    await userEvent.clear(amount)
    await userEvent.type(amount, '9')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(client.PATCH).toHaveBeenCalled())
    expect(client.PATCH.mock.calls[0]?.[1].body).toEqual({ expected_revision: 3, amount_usd: '9' })
  })

  it('keeps an edit and a revoke on the budget they opened on when it changes elsewhere', async () => {
    let current = { ...MANDATE, per_purchase_cap_usd: '5' } as Mandate
    const queries = new QueryClient()
    const refresh = () => queries.invalidateQueries({ queryKey: ['agent-panel-budgets', 'a1'] })
    const client = setup({ rows: () => [current], queries })
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }))
    current = { ...current, per_purchase_cap_usd: '2', revision: 4 } as Mandate
    await refresh()
    const amount = screen.getByLabelText('Amount in USD')
    await userEvent.clear(amount)
    await userEvent.type(amount, '8')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(client.PATCH).toHaveBeenCalled())
    expect(client.PATCH.mock.calls[0]?.[1].body).toEqual({ expected_revision: 3, amount_usd: '8' })
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke' }))
    await screen.findByRole('dialog')
    current = { ...current, id: 'm9' } as Mandate
    await refresh()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(client.DELETE).not.toHaveBeenCalled()
  })

  it('revokes only after the person confirms', async () => {
    const client = setup({ rows: [MANDATE] })
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke' }))
    expect(client.DELETE).not.toHaveBeenCalled()
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/cannot be turned back on/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke' }))
    await waitFor(() => expect(client.DELETE).toHaveBeenCalled())
  })

  it('says who pays when the owner pays for a recipient, and offers their own budget', async () => {
    setup({ recipient: true, funding: { source: 'shared', payer_name: 'Ada' } })
    expect(await screen.findByText('Paid by Ada.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Use my own spending budget' }))
    expect(screen.getByLabelText('Amount in USD')).toBeInTheDocument()
  })
})
