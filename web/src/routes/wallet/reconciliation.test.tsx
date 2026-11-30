import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { LEDGER_PAGE, RECONCILIATION } from '../../features/wallet/testing/fixtures'
import { json, renderAt, requestsTo, stubFetch } from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/reconciliation'
const SEPTEMBER = `${PAGE}?since=2026-09-01&until=2026-10-01`
const RECONCILIATION_API = 'GET /api/v1/wallet/finance/reconciliation'
const LEDGER_API = 'GET /api/v1/wallet/finance/ledger'

const PAST_PERIOD = {
  ...RECONCILIATION,
  period: {
    ...RECONCILIATION.period,
    since: '2026-09-01T00:00:00Z',
    until: '2026-10-01T00:00:00Z',
    complete: true,
    reconciled_through: '2026-10-01T00:05:00Z',
    opening_usd: '10.00',
    deposits_usd: '50.00',
    deposit_count: 2,
    settled_outflows_usd: '0',
    settled_count: 0,
    closing_ledger_usd: '60.00',
  },
}

function queryOf(req: Request | undefined) {
  if (!req) throw new Error('no request')
  return new URL(req.url).searchParams
}

describe('reconciliation', () => {
  it('shows the period statement by chain date', async () => {
    renderAt(SEPTEMBER, { [RECONCILIATION_API]: () => json(RECONCILIATION) })
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    const rows = within(statement).getAllByRole('row')
    const text = rows.map((r) => r.textContent)
    expect(text.some((t) => t?.includes('Opening ledger balance') && t.includes('$60.00'))).toBe(
      true,
    )
    expect(text.some((t) => t?.includes('Deposits') && t.includes('$100.00'))).toBe(true)
    expect(text.some((t) => t?.includes('Settled outflows') && t.includes('$37.50'))).toBe(true)
    expect(text.some((t) => t?.includes('Unexplained outflows') && t.includes('$0'))).toBe(true)
    expect(text.some((t) => t?.includes('Adjustments'))).toBe(true)
    expect(text.some((t) => t?.includes('$122.50'))).toBe(true)
    expect(within(statement).getByText(/Dated by chain date/)).toBeInTheDocument()
    expect(screen.getAllByText(/to date/).length).toBeGreaterThan(0)
  })

  it('says a period without earlier entries has no opening balance to check', async () => {
    renderAt(SEPTEMBER, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          period: {
            ...RECONCILIATION.period,
            opening_usd: null,
            opening_unknown_reason: 'no_journal_entries_before_bound',
            closing_ledger_usd: null,
            closing_unknown_reason: 'no_journal_entries_before_bound',
          },
        }),
    })
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    const opening = within(statement).getByText('The wallet had no entries before this period')
    expect(opening.closest('[style]')).toBeNull()
    expect(within(statement).queryByText(/^Unknown/)).toBeNull()
    expect(within(statement).queryByText(/gives the closing ledger balance/)).toBeNull()
    expect(
      within(statement).getByText(/no opening balance to check the totals against/),
    ).toBeInTheDocument()
    const bounds = within(statement)
      .getAllByRole('row')
      .filter((r) => /Opening|Ledger balance to date/.test(r.textContent ?? ''))
    expect(bounds).toHaveLength(2)
    for (const row of bounds) expect(row.textContent).not.toContain('$')
  })

  it('an ended period stays incomplete while reconciliation lags behind it', async () => {
    renderAt(SEPTEMBER, {
      [RECONCILIATION_API]: () =>
        json({
          ...PAST_PERIOD,
          period: {
            ...PAST_PERIOD.period,
            complete: false,
            reconciled_through: '2026-09-28T12:00:00Z',
          },
        }),
    })
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    expect(
      within(statement).getByText(/reconciled through 2026-09-28 12:00:00 UTC/i),
    ).toBeInTheDocument()
    expect(within(statement).getByText('Ledger balance to date')).toBeInTheDocument()
  })

  it('a complete period names how far reconciliation has read', async () => {
    renderAt(SEPTEMBER, { [RECONCILIATION_API]: () => json(PAST_PERIOD) })
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    expect(
      within(statement).getByText(/reconciled through 2026-10-01 00:05:00 UTC/i),
    ).toBeInTheDocument()
    expect(within(statement).getByText('Closing ledger balance')).toBeInTheDocument()
  })

  it('keeps current pending out of a past period', async () => {
    renderAt(SEPTEMBER, { [RECONCILIATION_API]: () => json(PAST_PERIOD) })
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    expect(within(statement).queryByText(/pending/i)).toBeNull()
    expect(within(statement).queryByText('$2.25')).toBeNull()
    expect(within(statement).getByText('Closing ledger balance')).toBeInTheDocument()
    const now = screen.getByRole('region', { name: 'Now' })
    expect(within(now).getByText('Pending Purchases')).toBeInTheDocument()
    expect(within(now).getByText(/\$2\.25/)).toBeInTheDocument()
  })

  it('shows the difference as unknown when the chain balance is unknown', async () => {
    renderAt(PAGE, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          current: {
            ...RECONCILIATION.current,
            chain_balance_usd: null,
            chain_observed_at: null,
            chain_error: 'chain_unavailable',
            unreconciled_difference_usd: null,
            unreconciled_difference_unknown_reason: 'chain_balance_unknown',
          },
        }),
    })
    const now = await screen.findByRole('region', { name: 'Now' })
    const difference = within(now).getByText('Unreconciled difference').closest('div')
    expect(difference).not.toBeNull()
    expect(
      within(difference as HTMLElement).getByText(/Unknown \(chain unavailable\)/),
    ).toBeInTheDocument()
    expect(within(now).queryByText('$0')).toBeNull()
    expect(within(now).queryByText('$3.00')).toBeNull()
  })

  it('a difference while purchases are pending is not a warning', async () => {
    renderAt(PAGE)
    const now = await screen.findByRole('region', { name: 'Now' })
    const value = within(now).getByText(/\$3\.00/)
    expect(value.textContent).toMatch(/movements Agnes has not processed yet/)
    expect(value.closest('[data-tone="warn"]')).toBeNull()
    expect(within(now).queryByText(/Unexplained difference/)).toBeNull()
  })

  it('a difference with nothing pending is a warning', async () => {
    renderAt(PAGE, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          current: {
            ...RECONCILIATION.current,
            pending_count: 0,
            pending_usd: '0',
            signed_count: 0,
            signed_pending_usd: '0',
          },
        }),
    })
    const now = await screen.findByRole('region', { name: 'Now' })
    const value = within(now).getByText('$3.00')
    expect(value.closest('[data-tone="warn"]')).not.toBeNull()
  })

  it('no difference is shown while reconciliation is not current', async () => {
    renderAt(PAGE, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          current: {
            ...RECONCILIATION.current,
            reconciliation_status: 'delayed',
            unreconciled_difference_usd: null,
            unreconciled_difference_unknown_reason: 'reconciliation_not_current',
          },
        }),
    })
    const now = await screen.findByRole('region', { name: 'Now' })
    const value = within(now).getByText(/movements Agnes has not processed yet/)
    expect(value.closest('[data-tone="warn"]')).toBeNull()
    expect(within(now).queryByText('$3.00')).toBeNull()
  })

  it('says in plain words why the last scan failed and how far payments were checked', async () => {
    renderAt(PAGE, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          current: {
            ...RECONCILIATION.current,
            reconciliation_status: 'delayed',
            checked_through: '2026-10-03T15:00:00Z',
            scan_failure: 'provider_refused_range',
            scan_failed_at: '2026-10-03T15:20:00Z',
          },
        }),
    })
    const now = await screen.findByRole('region', { name: 'Now' })
    expect(
      within(now).getByText(/payments checked through 2026-10-03 15:00:00 UTC/),
    ).toBeInTheDocument()
    expect(
      within(now).getByText(
        /the blockchain data provider refuses Agnes's queries as too large \(since 2026-10-03 15:20:00 UTC\)/,
      ),
    ).toBeInTheDocument()
  })

  it('says a rate-limited provider is retried and shows its answer as plain text', async () => {
    const answer = 'eth_getLogs: HTTP 429; RPC -32011; <b>request limit reached</b>'
    renderAt(PAGE, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          current: {
            ...RECONCILIATION.current,
            reconciliation_status: 'delayed',
            scan_failure: 'provider_rate_limited',
            scan_failure_detail: answer,
            scan_failed_at: '2026-10-03T15:20:00Z',
          },
        }),
    })
    const now = await screen.findByRole('region', { name: 'Now' })
    expect(
      within(now).getByText(
        /the blockchain data provider is limiting Agnes's requests; Agnes retries automatically/,
      ),
    ).toBeInTheDocument()
    const detail = within(now).getByText(answer)
    expect(detail.querySelector('b')).toBeNull()
  })

  it('shows no scan error line when the last scan succeeded', async () => {
    renderAt(PAGE)
    const now = await screen.findByRole('region', { name: 'Now' })
    expect(within(now).queryByText('Last scan error')).toBeNull()
  })

  it('shows the difference and when the chain was read', async () => {
    renderAt(PAGE)
    const now = await screen.findByRole('region', { name: 'Now' })
    expect(within(now).getByText(/\$3\.00/)).toBeInTheDocument()
    expect(within(now).getByText(/Read from the chain 2026-10-04 10:00:00 UTC/)).toBeInTheDocument()
    expect(within(now).getByText(/123456/)).toBeInTheDocument()
  })

  it('discloses entries dated by recording time', async () => {
    renderAt(SEPTEMBER, {
      [RECONCILIATION_API]: () =>
        json({
          ...RECONCILIATION,
          period: { ...RECONCILIATION.period, recorded_basis_entries: 4 },
        }),
    })
    expect(
      await screen.findByText(/4 entries in this period are dated by when/),
    ).toBeInTheDocument()
  })

  it('does not disclose when every entry has a chain date', async () => {
    renderAt(SEPTEMBER)
    await screen.findByRole('region', { name: 'Period statement' })
    expect(screen.queryByText(/dated by when/)).toBeNull()
  })

  it('explains the bridge', async () => {
    renderAt(SEPTEMBER)
    const bridge = await screen.findByRole('region', { name: 'Purchase date vs chain date' })
    for (const value of ['$37.00', '$37.50', '$0.50', '$2.25'])
      expect(within(bridge).getByText(value)).toBeInTheDocument()
    expect(within(bridge).getByText(/reserved/i, { selector: 'p' })).toBeInTheDocument()
    expect(within(bridge).getAllByText(/as of 2026-10-04 10:00:00 UTC/).length).toBeGreaterThan(0)
  })

  it('period lives in the URL', async () => {
    renderAt(SEPTEMBER)
    await screen.findByRole('region', { name: 'Period statement' })
    const recon = requestsTo('GET', '/api/v1/wallet/finance/reconciliation')
    expect(queryOf(recon[0]).get('since')).toBe('2026-09-01T00:00:00Z')
    expect(queryOf(recon[0]).get('until')).toBe('2026-10-01T00:00:00Z')
    const ledger = requestsTo('GET', '/api/v1/wallet/finance/ledger')
    expect(queryOf(ledger[0]).get('since')).toBe('2026-09-01T00:00:00Z')
  })

  it('drops an invalid period from the URL', async () => {
    renderAt(`${PAGE}?since=yesterday&until=2026-13-45&evil=1`)
    await screen.findByRole('region', { name: 'Period statement' })
    const q = queryOf(requestsTo('GET', '/api/v1/wallet/finance/reconciliation')[0])
    expect(q.get('since')).toMatch(/^\d{4}-\d{2}-01T00:00:00Z$/)
    expect(q.get('evil')).toBeNull()
  })

  it('a month preset changes the period', async () => {
    renderAt(SEPTEMBER)
    const picker = await screen.findByRole('combobox', { name: 'Period' })
    const now = new Date()
    const prev = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 2, 1))
    const value = prev.toISOString().slice(0, 7)
    fireEvent.click(picker)
    const label = `${prev.toLocaleString('en-US', { month: 'long', timeZone: 'UTC' })} ${prev.getUTCFullYear()}`
    fireEvent.click(await screen.findByRole('option', { name: label }))
    await waitFor(() => {
      const all = requestsTo('GET', '/api/v1/wallet/finance/reconciliation')
      expect(queryOf(all[all.length - 1]).get('since')).toBe(`${value}-01T00:00:00Z`)
    })
  })

  it('a custom range applies inclusive dates', async () => {
    renderAt(SEPTEMBER)
    fireEvent.change(await screen.findByLabelText('From'), { target: { value: '2026-08-01' } })
    fireEvent.change(screen.getByLabelText('To (inclusive)'), { target: { value: '2026-08-15' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply range' }))
    await waitFor(() => {
      const all = requestsTo('GET', '/api/v1/wallet/finance/reconciliation')
      const q = queryOf(all[all.length - 1])
      expect(q.get('since')).toBe('2026-08-01T00:00:00Z')
      expect(q.get('until')).toBe('2026-08-16T00:00:00Z')
    })
  })

  it('ledger rows show chain and recorded time', async () => {
    renderAt(SEPTEMBER)
    const ledger = await screen.findByRole('region', { name: 'Ledger entries' })
    expect(within(ledger).getByText('2026-10-02 10:00:05 UTC')).toBeInTheDocument()
    expect(within(ledger).getByText('2026-10-02 10:00:30 UTC')).toBeInTheDocument()
    expect(within(ledger).getByText(/Recording time/)).toBeInTheDocument()
    expect(within(ledger).getByText('-$0.50')).toBeInTheDocument()
    const purchase = within(ledger).getByRole('link', { name: 'p1' })
    expect(purchase).toHaveAttribute('href', '/wallet/purchases/p1')
    expect(fireEvent.click(purchase)).toBe(false)
  })

  it('ledger drill-down pages', async () => {
    renderAt(SEPTEMBER, {
      [LEDGER_API]: (req) =>
        new URL(req.url).searchParams.get('cursor') === 'c2'
          ? json({
              ...LEDGER_PAGE,
              entries: [{ ...LEDGER_PAGE.entries[0], id: 'j0', purchase_id: 'p0' }],
              next_cursor: null,
              last_page: true,
            })
          : json({ ...LEDGER_PAGE, next_cursor: 'c2', last_page: false, total: 3 }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Load more' }))
    expect(await screen.findByRole('link', { name: 'p0' })).toBeInTheDocument()
    expect(screen.getByText('All loaded')).toBeInTheDocument()
    expect(
      screen.getByText(/may miss an entry recorded later with an earlier chain date/),
    ).toBeInTheDocument()
    expect(screen.getByText(/the CSV export is the complete record/)).toBeInTheDocument()
    const cursors = requestsTo('GET', '/api/v1/wallet/finance/ledger').map((r) =>
      queryOf(r).get('cursor'),
    )
    expect(cursors).toContain('c2')
  })

  it('statement lines drill into ledger rows of that kind', async () => {
    renderAt(SEPTEMBER)
    const statement = await screen.findByRole('region', { name: 'Period statement' })
    fireEvent.click(within(statement).getByRole('link', { name: 'View deposits' }))
    await waitFor(() => {
      const all = requestsTo('GET', '/api/v1/wallet/finance/ledger')
      expect(queryOf(all[all.length - 1]).get('kind')).toBe('topup')
    })
  })

  it('links the period to its purchases', async () => {
    renderAt(SEPTEMBER)
    const link = await screen.findByRole('link', { name: 'View purchases reserved in this period' })
    expect(link.getAttribute('href')).toBe('/wallet/purchases?since=2026-09-01&until=2026-09-30')
  })

  it('purchases link sends the inclusive last day of a custom range', async () => {
    renderAt(`${PAGE}?since=2026-08-01&until=2026-08-16`)
    const link = await screen.findByRole('link', { name: 'View purchases reserved in this period' })
    expect(link.getAttribute('href')).toBe('/wallet/purchases?since=2026-08-01&until=2026-08-15')
  })

  it('ledger csv link carries the period', async () => {
    renderAt(SEPTEMBER)
    const link = await screen.findByRole('link', { name: 'Download ledger CSV' })
    const url = new URL(link.getAttribute('href') ?? '', 'http://localhost')
    expect(url.pathname).toBe('/api/v1/wallet/finance/ledger')
    expect(url.searchParams.get('since')).toBe('2026-09-01T00:00:00Z')
    expect(url.searchParams.get('until')).toBe('2026-10-01T00:00:00Z')
    expect(url.searchParams.get('format')).toBe('csv')
    expect(url.searchParams.get('limit')).toBeNull()
  })

  it('a failed report says so', async () => {
    renderAt(PAGE, {
      [RECONCILIATION_API]: () => json({ detail: { code: 'boom' } }, 500),
    })
    expect(await screen.findByText(/Couldn't load the reconciliation\./)).toBeInTheDocument()
  })
})
