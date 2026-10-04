import { fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PURCHASE, PURCHASE_PAGE, TX } from '../../../features/wallet/testing/fixtures'
import {
  json,
  renderAt,
  requests,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/purchases'

describe('WalletPage purchases', () => {
  it('lists purchases with a transaction link and filters the CSV download', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    const row = rowWith('Research agent')
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(row.getByText('https://api.example.com')).toBeInTheDocument()
    expect(row.getByText('$0.50')).toBeInTheDocument()
    expect(row.getByText('settled')).toBeInTheDocument()
    expect(row.getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://basescan.org/tx/${TX}`,
    )

    fireEvent.change(screen.getByLabelText('User'), { target: { value: 'user-ada' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'Download CSV' })).toHaveAttribute(
        'href',
        '/api/v1/wallet/finance/purchases?user_id=user-ada&format=csv',
      ),
    )
    await waitFor(() =>
      expect(requests.some((r) => new URL(r.url).searchParams.get('user_id') === 'user-ada')).toBe(
        true,
      ),
    )
  })

  it('links each transaction on the network of its own purchase', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/finance/purchases': () =>
        json({ ...PURCHASE_PAGE, purchases: [{ ...PURCHASE, network: 'base-sepolia' }] }),
    })
    await screen.findByText('Research agent')
    expect(rowWith('Research agent').getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://sepolia.basescan.org/tx/${TX}`,
    )
  })

  it('sends a date range, the end date inclusive', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-10-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-10-02' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }))
    await waitFor(() =>
      expect(
        requests.some((r) => {
          const params = new URL(r.url).searchParams
          return (
            params.get('since') === '2026-10-01T00:00:00Z' &&
            params.get('until') === '2026-10-03T00:00:00Z'
          )
        }),
      ).toBe(true),
    )
  })

  it('says when more purchases exist than the table shows', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/finance/purchases': () =>
        json({ ...PURCHASE_PAGE, last_page: false, next_cursor: 'c1' }),
    })
    expect(
      await screen.findByText(
        /Showing the newest 200 matching purchases — narrow the date range to see older ones/,
      ),
    ).toBeInTheDocument()
    expect(screen.getByText(/CSV holds every matching purchase/)).toBeInTheDocument()
  })

  it('says nothing about a cap below the limit', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    expect(screen.queryByText(/Showing the newest/)).toBeNull()
  })

  it('shows an empty state', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/finance/purchases': () =>
        json({ ...PURCHASE_PAGE, purchases: [], total: 0 }),
    })
    expect(await screen.findByText('No purchases match these filters.')).toBeInTheDocument()
  })

  it('shows a load failure readably', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/finance/purchases': () =>
        json({ detail: { code: 'wallet_grant_required' } }, 403),
    })
    expect(
      await screen.findByText(/Failed to load purchases: Wallet grant required/),
    ).toBeInTheDocument()
  })
})
