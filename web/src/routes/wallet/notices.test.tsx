import { fireEvent, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, requests, stubFetch } from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/notices'

describe('WalletPage notices', () => {
  it('keeps the order the server sends', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    const titles = screen.getAllByText(/(Older|Newer) notice/).map((n) => n.textContent)
    expect(titles).toEqual(['Older notice', 'Newer notice'])
  })

  it('asks the server for the selected kind', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    fireEvent.click(screen.getByRole('combobox', { name: 'Notice kind' }))
    fireEvent.click(await screen.findByRole('option', { name: 'Low balance' }))
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            new URL(r.url).pathname === '/api/v1/wallet/notices' &&
            new URL(r.url).searchParams.get('kind') === 'wallet.low_balance',
        ),
      ).toBe(true),
    )
  })
})

describe('WalletPage notices paging', () => {
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
      id: `n${from + i}`,
      kind: 'wallet.topup',
      title: `Notice ${from + i}`,
      message: 'm',
      created_at: new Date(Date.UTC(2026, 9, 2, 8, 0, 0) - i * 1000).toISOString(),
      delivered_at: null,
    }))

  it('loads the next older page from the cursor and keeps the kind', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/notices': (r) => {
        const params = new URL(r.url).searchParams
        return json({ notices: params.get('before') ? page(1000, 2) : page(0, 200) })
      },
    })
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    await screen.findByText('Notice 1000')
    expect(screen.getByText('Notice 0')).toBeTruthy()
    const cursor = requests.map((r) => new URL(r.url).searchParams).find((p) => p.get('before'))
    expect(cursor?.get('before')).toBe('2026-10-02T07:56:41.000Z')
    expect(cursor?.get('before_id')).toBe('n199')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })

  it('keeps the loaded notices when an older page fails', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/notices': (r) =>
        new URL(r.url).searchParams.get('before')
          ? json({ detail: 'boom' }, 500)
          : json({ notices: page(0, 200) }),
    })
    await screen.findByText('Notice 0')
    fireEvent.click(screen.getByRole('button', { name: 'Load older' }))
    expect(await screen.findByText(/Failed to load older notices/)).toBeTruthy()
    expect(screen.getByText('Notice 0')).toBeTruthy()
  })

  it('offers no older page when the first one is not full', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    expect(screen.queryByRole('button', { name: 'Load older' })).toBeNull()
  })
})
