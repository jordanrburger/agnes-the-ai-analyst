import { fireEvent, screen, waitFor, within } from '@testing-library/react'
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

const PAYEE = '0x1234567890abcdef1234567890abcdef12345678'

const notice = (over: Record<string, unknown>) => ({
  id: 'n9',
  kind: 'wallet.low_balance',
  severity: 'urgent',
  incident_key: 'low_balance:wallet:w1',
  title: 'Agent Wallet balance is low',
  message: 'The Agent Wallet holds 2.00 USD, below 10.00 USD.',
  related: null,
  created_at: '2026-10-02T08:00:00Z',
  delivered_at: null,
  ...over,
})

const only = (...notices: Record<string, unknown>[]) => ({
  'GET /api/v1/wallet/notices': () => json({ notices }),
})

const noticeRequests = () =>
  requests
    .map((r) => new URL(r.url))
    .filter((u) => u.pathname === '/api/v1/wallet/notices')
    .map((u) => u.searchParams)

describe('WalletPage readable notices', () => {
  it('shows readable events not kind tags', async () => {
    renderAt(PAGE, only(notice({})))
    const row = (await screen.findByText('Low balance')).closest('tr')
    expect(row).toBeTruthy()
    const cells = within(row as HTMLElement)
    expect(cells.getByText('The Agent Wallet holds 2.00 USD, below 10.00 USD.')).toBeTruthy()
    expect(cells.getByText(/chain balance fell below the warning threshold/i)).toBeTruthy()
    expect(cells.getByText('Urgent')).toBeTruthy()
    expect(cells.getByText('wallet.low_balance').closest('details')).toBeTruthy()
  })

  it('links the related record', async () => {
    renderAt(
      PAGE,
      only(notice({ related: { type: 'purchase', id: 'p1', href: '/wallet/purchases/p1' } })),
    )
    const link = await screen.findByRole('link', { name: 'Purchase p1' })
    expect(link.getAttribute('href')).toBe('/wallet/purchases/p1')
  })

  it('ignores a related link outside the wallet', async () => {
    renderAt(
      PAGE,
      only(notice({ related: { type: 'purchase', id: 'p1', href: 'https://evil.example/p1' } })),
    )
    expect(await screen.findByText('Purchase p1')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Purchase p1' })).toBeNull()
  })

  it('shortens addresses with copy', async () => {
    renderAt(
      PAGE,
      only(
        notice({
          kind: 'merchant.new',
          severity: 'warning',
          title: 'New Merchant paid',
          message: `Agent Scout made the first Wallet Purchase from https://api.example (payee ${PAYEE}).`,
        }),
      ),
    )
    expect(await screen.findByText('0x1234…5678')).toBeTruthy()
    expect(screen.getByText('New merchant paid')).toBeTruthy()
    expect(screen.queryByText(new RegExp(PAYEE))).toBeNull()
    expect(screen.getByRole('button', { name: 'Copy address' })).toBeTruthy()
  })

  it('kind filter lives in the URL', async () => {
    renderAt(`${PAGE}?kind=wallet.topup`)
    await waitFor(() =>
      expect(noticeRequests().some((p) => p.get('kind') === 'wallet.topup')).toBe(true),
    )
    expect(noticeRequests().every((p) => p.get('kind') === 'wallet.topup')).toBe(true)
    expect(screen.getByRole('combobox', { name: 'Notice kind' }).textContent).toContain('Top-up')
  })

  it('drops an unknown kind from the URL', async () => {
    renderAt(`${PAGE}?kind=bogus`)
    await screen.findByText('Newer notice')
    expect(noticeRequests().every((p) => p.get('kind') === null)).toBe(true)
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
  })

  it('clear filters resets the kind', async () => {
    renderAt(`${PAGE}?kind=wallet.topup`)
    fireEvent.click(await screen.findByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(noticeRequests().some((p) => p.get('kind') === null)).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull())
  })

  it('separates live conditions from the notice log', async () => {
    renderAt(PAGE)
    await screen.findByText('Newer notice')
    expect(screen.getByText(/sent is not the same as handled/i)).toBeTruthy()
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
