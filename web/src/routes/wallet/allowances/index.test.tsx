import { fireEvent, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ALLOWANCE } from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  handle,
  json,
  renderAt,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/allowances'

describe('WalletPage allowances', () => {
  it('edits a user allowance', async () => {
    renderAt(PAGE, {
      'PUT /api/v1/wallet/allowances/user-ada': () => json({ ...ALLOWANCE, frozen: true }),
    })
    await screen.findByText('$50.00')
    fireEvent.click(rowWith('$50.00').getByRole('button', { name: 'Edit' }))
    fireEvent.change(await screen.findByLabelText(/Daily limit/), { target: { value: '7' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /Frozen/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada')).toEqual({
      daily_usd: '7',
      monthly_usd: '50.00',
      frozen: true,
    })
  })

  it('lists each allowance by email and name', async () => {
    renderAt(PAGE)
    await screen.findByText('$50.00')
    const row = rowWith('$50.00')
    expect(row.getByText('ada@example.com')).toBeInTheDocument()
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
  })

  it('sets a new allowance by email', async () => {
    renderAt(PAGE)
    handle('PUT', '/api/v1/wallet/allowances/bob%40example.com', () =>
      json({ ...ALLOWANCE, user_id: 'user-bob', email: 'bob@example.com' }),
    )
    await screen.findByText('$50.00')
    fireEvent.click(screen.getByRole('button', { name: 'Set allowance' }))
    fireEvent.change(await screen.findByLabelText(/Email/), {
      target: { value: 'bob@example.com' },
    })
    fireEvent.change(screen.getByLabelText(/Daily limit/), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
  })
})
