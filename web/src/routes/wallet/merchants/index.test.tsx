import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MERCHANT } from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requests,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/merchants'

describe('WalletPage merchants', () => {
  it('renders merchant spend when the server reports it', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/merchants': () =>
        json([
          {
            ...MERCHANT,
            spent_today_usd: '0.75',
            spent_month_usd: '9.25',
            outstanding_usd: '0.10',
          },
        ]),
    })
    await screen.findByText('Example API')
    const row = rowWith('Example API')
    expect(row.getByText('$0.75')).toBeInTheDocument()
    expect(row.getByText('$9.25')).toBeInTheDocument()
    expect(row.getByText('$0.10')).toBeInTheDocument()
  })

  it('blocks a merchant only with a reason', async () => {
    renderAt(PAGE, {
      'PATCH /api/v1/wallet/merchants/mer1': () =>
        json({ ...MERCHANT, status: 'blocked', status_reason: 'overcharging' }),
    })
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Block' }))
    const confirm = await screen.findByRole('button', { name: 'Block merchant' })
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'overcharging' } })
    expect(confirm).toBeEnabled()
    fireEvent.click(confirm)
    await screen.findByText('Merchant blocked')
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'blocked',
      reason: 'overcharging',
    })
  })

  it('unblocks a merchant only after a confirmation', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/merchants': () =>
        json([{ ...MERCHANT, status: 'blocked', status_reason: 'overcharging' }]),
      'PATCH /api/v1/wallet/merchants/mer1': () => json(MERCHANT),
    })
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Unblock' }))
    expect(requests.some((r) => r.method === 'PATCH')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: /Unblock Example API/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unblock' }))
    await screen.findByText('Merchant reset to observed')
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({ status: 'observed' })
  })

  it('demotes a merchant only after a confirmation', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/merchants': () =>
        json([{ ...MERCHANT, status: 'promoted', daily_usd: '1', monthly_usd: '10' }]),
      'PATCH /api/v1/wallet/merchants/mer1': () => json(MERCHANT),
    })
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Demote' }))
    expect(requests.some((r) => r.method === 'PATCH')).toBe(false)
    const dialog = screen.getByRole('dialog', { name: /Demote Example API/ })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Demote' }))
    await screen.findByText('Merchant reset to observed')
  })

  it('shows a promote refusal readably', async () => {
    renderAt(PAGE, {
      'PATCH /api/v1/wallet/merchants/mer1': () =>
        json(
          { detail: { code: 'invalid_amount', message: 'daily_usd is not a decimal number' } },
          422,
        ),
    })
    await screen.findByText('Example API')
    fireEvent.click(rowWith('Example API').getByRole('button', { name: 'Promote' }))
    fireEvent.change(await screen.findByLabelText(/Daily ceiling/), { target: { value: 'x' } })
    fireEvent.change(screen.getByLabelText(/Monthly ceiling/), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: 'Promote merchant' }))
    expect(
      await screen.findByText(
        'The amount is not valid: daily_usd is not a decimal number (invalid_amount)',
      ),
    ).toBeInTheDocument()
  })
})
