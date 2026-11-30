import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  DELETED_USER,
  OVERVIEW_READER,
  PURCHASE,
  PURCHASE_PAGE,
  TX,
} from '../../../features/wallet/testing/fixtures'
import {
  json,
  renderAt,
  requestsTo,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/purchases'
const LIST = '/api/v1/wallet/finance/purchases'

function listParams(): URLSearchParams[] {
  return requestsTo('GET', LIST).map((r) => new URL(r.url).searchParams)
}

function lastParams(): URLSearchParams {
  const all = listParams()
  const last = all[all.length - 1]
  if (!last) throw new Error('no purchases request')
  return last
}

async function waitForParams(check: (p: URLSearchParams) => boolean) {
  await waitFor(() => expect(listParams().some(check)).toBe(true))
}

describe('Wallet purchases', () => {
  it('lists purchases with names, a merchant link and a settlement link', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    const row = rowWith('Research agent')
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(row.getByText('$0.50')).toBeInTheDocument()
    expect(row.getByText('2026-10-02 10:00:00 UTC')).toBeInTheDocument()
    expect(row.getByRole('link', { name: 'Example API' })).toHaveAttribute(
      'href',
      '/wallet/merchants?q=https%3A%2F%2Fapi.example.com',
    )
    expect(row.getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://basescan.org/tx/${TX}`,
    )
    expect(screen.getByText(/1 matching purchase/)).toBeInTheDocument()
    expect(screen.getByText('As of 2026-10-04 10:00:00 UTC')).toBeInTheDocument()
  })

  it('filters live in the URL and survive reload', async () => {
    renderAt(`${PAGE}?user=user-ada&state=reserved&state=signed&since=2026-10-01&until=2026-10-02`)
    await screen.findByText('Research agent')
    const params = lastParams()
    expect(params.get('user_id')).toBe('user-ada')
    expect(params.getAll('state')).toEqual(['reserved', 'signed'])
    expect(params.get('since')).toBe('2026-10-01T00:00:00Z')
    expect(params.get('until')).toBe('2026-10-03T00:00:00Z')
    expect(screen.getByRole('button', { name: 'Remove filter Person: Ada Lovelace' })).toBeVisible()
  })

  it('accepts the overview drill-down with repeated states and a plain date', async () => {
    renderAt(`${PAGE}?state=reserved&state=signed&since=2026-10-01`)
    await screen.findByText('Research agent')
    const params = lastParams()
    expect(params.getAll('state')).toEqual(['reserved', 'signed'])
    expect(params.get('since')).toBe('2026-10-01T00:00:00Z')
  })

  it('keeps ISO timestamps exact', async () => {
    renderAt(`${PAGE}?state=settled&since=2026-10-01T08:30:00Z&until=2026-10-02T00:00:00%2B02:00`)
    await screen.findByText('Research agent')
    const params = lastParams()
    expect(params.getAll('state')).toEqual(['settled'])
    expect(params.get('since')).toBe('2026-10-01T08:30:00Z')
    expect(params.get('until')).toBe('2026-10-02T00:00:00+02:00')
  })

  it('invalid ids and dates in the URL are dropped', async () => {
    renderAt(
      `${PAGE}?user=bad%20id!&agent=${'a'.repeat(65)}&since=2026-13-45&until=yesterday&state=bogus&sort=price&order=up&extra=1`,
    )
    await screen.findByText('Research agent')
    const params = lastParams()
    for (const key of ['user_id', 'agent_id', 'since', 'until', 'state', 'extra'])
      expect(params.has(key)).toBe(false)
    expect(params.get('sort')).toBe('reserved_at')
    expect(params.get('order')).toBe('desc')
    expect(screen.queryByRole('button', { name: /Remove filter/ })).toBeNull()
  })

  it('loads the next page from the cursor', async () => {
    const second = { ...PURCHASE, id: 'p2', purpose: 'second page' }
    renderAt(PAGE, {
      [`GET ${LIST}`]: (req) =>
        new URL(req.url).searchParams.get('cursor') === 'c1'
          ? json({ ...PURCHASE_PAGE, purchases: [second], total: 2 })
          : json({ ...PURCHASE_PAGE, last_page: false, next_cursor: 'c1', total: 2 }),
    })
    await screen.findByText('report')
    expect(screen.queryByText('All loaded')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(await screen.findByText('second page')).toBeInTheDocument()
    expect(screen.getByText('report')).toBeInTheDocument()
    expect(lastParams().get('cursor')).toBe('c1')
    expect(screen.getByText('All loaded')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()
  })

  it('sorts on the server', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: 'Sort by amount' }))
    await waitForParams((p) => p.get('sort') === 'amount' && p.get('order') === 'desc')
    await screen.findByRole('button', { name: 'Sort by amount, ascending' })
    fireEvent.click(screen.getByRole('button', { name: 'Sort by amount, ascending' }))
    await waitForParams((p) => p.get('sort') === 'amount' && p.get('order') === 'asc')
    expect(
      await screen.findByRole('button', { name: 'Sort by amount, descending' }),
    ).toBeInTheDocument()
  })

  it('largest preset orders by amount descending', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: 'Largest' }))
    await waitForParams((p) => p.get('sort') === 'amount' && p.get('order') === 'desc')
  })

  it('offers every payment state in the Filter menu, not as a bare box of checkboxes', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    expect(screen.queryByRole('group', { name: 'Payment state' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    for (const label of [
      'Reserved',
      'Signed, not settled',
      'Settled',
      'Released, nothing paid',
      'Refused',
    ]) {
      expect(screen.getByRole('checkbox', { name: label })).toBeInTheDocument()
    }
  })

  it('a ticked payment state filters on the server and shows as a chip', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Settled' }))
    await waitForParams((p) => p.getAll('state').join(',') === 'settled')
    fireEvent.click(await screen.findByRole('button', { name: 'Clear Payment state filter' }))
    await waitForParams((p) => !p.has('state'))
  })

  it('unresolved preset filters reserved and signed', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: 'Unresolved' }))
    await waitForParams((p) => p.getAll('state').join(',') === 'reserved,signed')
  })

  it('last 7 days preset sets the start date', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: 'Last 7 days' }))
    const start = new Date()
    start.setUTCDate(start.getUTCDate() - 6)
    const since = `${start.toISOString().slice(0, 10)}T00:00:00Z`
    await waitForParams((p) => p.get('since') === since && !p.has('until'))
  })

  it('reader filters by active and deleted people', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByText('Research agent')
    fireEvent.change(screen.getByLabelText('Person'), { target: { value: 'ada' } })
    const people = await screen.findByRole('list', { name: 'Matching people' })
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/v1/wallet/finance/funding-users').some(
          (r) => new URL(r.url).searchParams.get('q') === 'ada',
        ),
      ).toBe(true),
    )
    const active = within(people).getByRole('button', { name: 'Ada Lovelace' })
    expect(active).not.toHaveAttribute('title')
    fireEvent.click(active)
    await waitForParams((p) => p.get('user_id') === 'user-ada')
    fireEvent.change(screen.getByLabelText('Person'), { target: { value: 'user-go' } })
    const deleted = await screen.findByRole('button', { name: 'Deleted user' })
    expect(deleted).toHaveAttribute('title', DELETED_USER.id)
    fireEvent.click(deleted)
    await waitForParams((p) => p.get('user_id') === DELETED_USER.id)
    expect(screen.getByRole('button', { name: 'Remove filter Person: Deleted user' })).toBeVisible()
  })

  it('filters by merchant name', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    fireEvent.change(screen.getByLabelText('Merchant'), { target: { value: 'example' } })
    const merchants = await screen.findByRole('list', { name: 'Matching merchants' })
    fireEvent.click(within(merchants).getByRole('button', { name: /Example API/ }))
    await waitForParams((p) => p.get('merchant_id') === 'mer1')
    expect(
      await screen.findByRole('button', { name: 'Remove filter Merchant: Example API' }),
    ).toBeVisible()
  })

  it('clears every filter', async () => {
    renderAt(`${PAGE}?user=user-ada&sort=amount&order=asc`)
    await screen.findByText('Research agent')
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitForParams(
      (p) => !p.has('user_id') && p.get('sort') === 'reserved_at' && p.get('order') === 'desc',
    )
  })

  it('csv link carries the same filters and no limit', async () => {
    renderAt(`${PAGE}?user=user-ada&state=reserved&sort=amount&order=asc`)
    await screen.findByText('Research agent')
    const href = screen.getByRole('link', { name: 'Download CSV' }).getAttribute('href') ?? ''
    const url = new URL(href, 'http://localhost')
    expect(url.pathname).toBe(LIST)
    expect(url.searchParams.get('user_id')).toBe('user-ada')
    expect(url.searchParams.getAll('state')).toEqual(['reserved'])
    expect(url.searchParams.get('sort')).toBe('amount')
    expect(url.searchParams.get('order')).toBe('asc')
    expect(url.searchParams.get('format')).toBe('csv')
    expect(url.searchParams.has('limit')).toBe(false)
    expect(url.searchParams.has('cursor')).toBe(false)
  })

  it('renders purpose as plain text', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () =>
        json({ ...PURCHASE_PAGE, purchases: [{ ...PURCHASE, purpose: '<b>x</b>' }] }),
    })
    expect(await screen.findByText('<b>x</b>')).toBeInTheDocument()
    expect(document.querySelector('td b')).toBeNull()
  })

  it('expands a long purpose', async () => {
    const purpose = 'Find the quarterly numbers '.repeat(6).trim()
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ ...PURCHASE_PAGE, purchases: [{ ...PURCHASE, purpose }] }),
    })
    await screen.findByText('Research agent')
    expect(screen.queryByText(purpose)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show full purpose' }))
    expect(screen.getByText(purpose)).toBeInTheDocument()
  })

  it('shows names and deleted users', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () =>
        json({ ...PURCHASE_PAGE, purchases: [{ ...PURCHASE, funding_user: DELETED_USER }] }),
    })
    await screen.findByText('Research agent')
    const deleted = rowWith('Research agent')
    expect(deleted.getByText('Deleted user')).toBeInTheDocument()
    expect(deleted.queryByText(/user-gone/)).not.toBeInTheDocument()
  })

  it('payment state and delivery outcome are separate columns', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    expect(screen.getByRole('columnheader', { name: 'Payment state' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Delivery outcome' })).toBeInTheDocument()
    const row = rowWith('Research agent')
    expect(row.getByText('Settled')).toBeInTheDocument()
    expect(row.getByText('Response received')).toBeInTheDocument()
  })

  it('no http status in the table', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    expect(screen.queryByRole('columnheader', { name: /HTTP|Status code/i })).toBeNull()
    expect(screen.getByRole('table').textContent).not.toMatch(/\b200\b/)
  })

  it('a row opens the purchase', async () => {
    renderAt(PAGE)
    await screen.findByText('Research agent')
    expect(
      rowWith('Research agent').getByRole('link', { name: '2026-10-02 10:00:00 UTC' }),
    ).toHaveAttribute('href', '/wallet/purchases/p1')
  })

  it('shows an empty state', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ ...PURCHASE_PAGE, purchases: [], total: 0 }),
    })
    expect(await screen.findByText('No purchases match these filters.')).toBeInTheDocument()
  })

  it('shows a load failure readably', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ detail: { code: 'wallet_grant_required' } }, 403),
    })
    expect(
      await screen.findByText(/Failed to load purchases: Wallet grant required/),
    ).toBeInTheDocument()
  })
})
