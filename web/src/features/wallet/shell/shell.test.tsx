import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  FREEZE_RESULT,
  LOW_BALANCE,
  OVERDUE_SETTLEMENT,
  OVERVIEW_FROZEN,
  OVERVIEW_HALTED,
  OVERVIEW_READER,
  OVERVIEW_V2,
  WALLET_FROZEN_STATE,
  WALLET_STATE,
} from '../testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from '../testing/harness'
import { freshnessText } from './WalletStatusLine'

stubFetch()

const PAGE = '/wallet/notices'
const OVERVIEW = 'GET /api/v1/wallet/overview'

function minutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString()
}

async function header() {
  const title = await screen.findByRole('heading', { level: 1, name: 'Agent Wallet' })
  const el = title.closest('section')
  if (!el) throw new Error('no page header')
  return within(el)
}

describe('wallet header', () => {
  it('shows test funds and network', async () => {
    renderAt(PAGE, {
      [OVERVIEW]: () =>
        json({
          ...OVERVIEW_V2,
          reconciliation: { ...OVERVIEW_V2.reconciliation, checked_at: minutesAgo(3) },
        }),
    })
    expect(await (await header()).findByText('Test funds')).toBeInTheDocument()
    expect((await header()).getByText('Base Sepolia')).toBeInTheDocument()
    expect((await header()).getByText('Active')).toBeInTheDocument()
    expect((await header()).getByText('Reconciled 3 min ago')).toBeInTheDocument()
  })

  it('shows the provider answer of a failed scan as plain text', async () => {
    const answer = 'eth_getLogs: HTTP 429; <i>request limit reached</i>'
    renderAt(PAGE, {
      [OVERVIEW]: () =>
        json({
          ...OVERVIEW_V2,
          reconciliation: {
            ...OVERVIEW_V2.reconciliation,
            status: 'delayed',
            failure: 'provider_rate_limited',
            failure_detail: answer,
          },
        }),
    })
    const detail = await (await header()).findByText(answer)
    expect(detail.querySelector('i')).toBeNull()
  })

  it('shows real funds on base', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json({ ...OVERVIEW_V2, funds: 'real', network: 'base' }) })
    expect(await (await header()).findByText('Real funds')).toBeInTheDocument()
    expect((await header()).getByText('Base')).toBeInTheDocument()
  })

  it('names delayed and halted reconciliation', () => {
    const now = Date.parse('2026-10-04T10:00:00Z')
    expect(
      freshnessText({ status: 'delayed', checked_at: '2026-10-04T09:15:00Z' } as never, now),
    ).toBe('Reconciliation delayed, last checked 45 min ago')
    expect(
      freshnessText(
        {
          status: 'delayed',
          checked_at: '2026-10-04T09:59:00Z',
          checked_through: '2026-10-03T15:00:00Z',
          failure: 'provider_refused_range',
        } as never,
        now,
      ),
    ).toBe(
      "Reconciliation delayed, payments checked up to 19 h ago: the blockchain data provider refuses Agnes's queries as too large",
    )
    expect(
      freshnessText(
        {
          status: 'delayed',
          checked_at: '2026-10-04T09:59:00Z',
          checked_through: '2026-10-03T15:00:00Z',
          failure: 'provider_rate_limited',
        } as never,
        now,
      ),
    ).toBe(
      "Reconciliation delayed, payments checked up to 19 h ago: the blockchain data provider is limiting Agnes's requests; Agnes retries automatically",
    )
    expect(
      freshnessText(
        {
          status: 'delayed',
          checked_at: '2026-10-04T09:59:00Z',
          checked_through: '2026-10-04T08:00:00Z',
          failure: null,
        } as never,
        now,
      ),
    ).toBe('Reconciliation delayed, payments checked up to 2 h ago')
    expect(freshnessText({ status: 'halted', checked_at: null } as never, now)).toBe(
      'Reconciliation halted',
    )
    expect(freshnessText({ status: 'current', checked_at: null } as never, now)).toBe(
      'Reconciliation not checked yet',
    )
  })

  it('reader sees no freeze button', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json(OVERVIEW_READER) })
    await (await header()).findByText('Test funds')
    expect(screen.queryByRole('button', { name: 'Freeze wallet' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Unfreeze wallet' })).not.toBeInTheDocument()
  })

  it('offers neither freeze nor unfreeze for a wallet that is neither active nor frozen', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json({ ...OVERVIEW_V2, status: 'retired' }) })
    await (await header()).findByText('Test funds')
    expect(screen.queryByRole('button', { name: 'Freeze wallet' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Unfreeze wallet' })).not.toBeInTheDocument()
  })

  it('freeze asks for a reason, shows exposure before and the result after', async () => {
    renderAt(PAGE, { 'POST /api/v1/wallet/freeze': () => json(FREEZE_RESULT) })
    fireEvent.click(await (await header()).findByRole('button', { name: 'Freeze wallet' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('$1.50')).toBeInTheDocument()
    expect(dialog.getByText('Remaining Exposure now')).toBeInTheDocument()
    const confirm = dialog.getByRole('button', { name: 'Freeze wallet' })
    expect(confirm).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: '  Unknown merchant charged twice ' },
    })
    expect(confirm).toBeEnabled()
    const overviewReads = requestsTo('GET', '/api/v1/wallet/overview').length
    fireEvent.click(confirm)
    const result = within(await screen.findByRole('dialog', { name: 'Wallet frozen' }))
    expect(result.getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(result.getByText('active')).toBeInTheDocument()
    expect(result.getByText('frozen')).toBeInTheDocument()
    expect(result.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(await bodyOf('POST', '/api/v1/wallet/freeze')).toEqual({
      reason: 'Unknown merchant charged twice',
    })
    await waitFor(() =>
      expect(requestsTo('GET', '/api/v1/wallet/overview').length).toBeGreaterThan(overviewReads),
    )
    fireEvent.click(result.getAllByRole('button', { name: 'Close' }).at(-1)!)
    expect(screen.queryByRole('dialog', { name: 'Wallet frozen' })).not.toBeInTheDocument()
  })

  it('freezing from the mandates page refetches the mandates', async () => {
    renderAt('/wallet/mandates', { 'POST /api/v1/wallet/freeze': () => json(FREEZE_RESULT) })
    await waitFor(() =>
      expect(requestsTo('GET', '/api/v1/wallet/finance/mandates').length).toBeGreaterThan(0),
    )
    const mandateReads = requestsTo('GET', '/api/v1/wallet/finance/mandates').length
    fireEvent.click(await (await header()).findByRole('button', { name: 'Freeze wallet' }))
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), { target: { value: 'x' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Freeze wallet' }))
    await screen.findByRole('dialog', { name: 'Wallet frozen' })
    await waitFor(() =>
      expect(requestsTo('GET', '/api/v1/wallet/finance/mandates').length).toBeGreaterThan(
        mandateReads,
      ),
    )
  })

  it('shows a refused freeze in the dialog', async () => {
    renderAt(PAGE, {
      'POST /api/v1/wallet/freeze': () => json({ detail: { code: 'wallet_not_active' } }, 409),
    })
    fireEvent.click(await (await header()).findByRole('button', { name: 'Freeze wallet' }))
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), { target: { value: 'x' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Freeze wallet' }))
    expect(
      await dialog.findByText('The wallet is not active (wallet_not_active)'),
    ).toBeInTheDocument()
  })

  it('unfreezes with an optional reason', async () => {
    renderAt(PAGE, {
      [OVERVIEW]: () => json(OVERVIEW_FROZEN),
      'POST /api/v1/wallet/unfreeze': () =>
        json({ ...FREEZE_RESULT, before: WALLET_FROZEN_STATE, after: WALLET_STATE }),
    })
    fireEvent.click(await (await header()).findByRole('button', { name: 'Unfreeze wallet' }))
    const dialog = within(await screen.findByRole('dialog'))
    expect(dialog.getByLabelText('Reason (optional)')).toBeInTheDocument()
    fireEvent.click(dialog.getByRole('button', { name: 'Unfreeze wallet' }))
    expect(await screen.findByRole('dialog', { name: 'Wallet unfrozen' })).toBeInTheDocument()
    expect(await bodyOf('POST', '/api/v1/wallet/unfreeze')).toEqual({})
  })
})

describe('wallet banners', () => {
  it('frozen banner shows who when why', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json(OVERVIEW_FROZEN) })
    const banner = within(await screen.findByRole('region', { name: 'Agent Wallet is frozen' }))
    expect(banner.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(banner.getByText(/2026-10-03 09:00:00 UTC/)).toBeInTheDocument()
    expect(banner.getByText('Unknown merchant charged twice')).toBeInTheDocument()
    expect(banner.getByText(/Every new purchase by every agent is refused/)).toBeInTheDocument()
    expect((await header()).getByText('Frozen')).toBeInTheDocument()
  })

  it('renders a frozen reason as plain text', async () => {
    renderAt(PAGE, {
      [OVERVIEW]: () => json({ ...OVERVIEW_FROZEN, status_reason: '<b>stop</b>' }),
    })
    expect(await screen.findByText('<b>stop</b>')).toBeInTheDocument()
  })

  it('banners link to their next action', async () => {
    renderAt(PAGE, {
      [OVERVIEW]: () =>
        json({
          ...OVERVIEW_V2,
          action_items: [
            LOW_BALANCE,
            OVERDUE_SETTLEMENT,
            { ...LOW_BALANCE, key: 'x', title: 'Elsewhere', action_href: 'https://evil.example' },
          ],
        }),
    })
    const urgent = await screen.findByRole('region', { name: OVERDUE_SETTLEMENT.title })
    const warning = screen.getByRole('region', { name: LOW_BALANCE.title })
    expect(urgent.compareDocumentPosition(warning) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(within(urgent).getByRole('link', { name: 'Review signed purchases' })).toHaveAttribute(
      'href',
      OVERDUE_SETTLEMENT.action_href,
    )
    expect(within(warning).getByRole('link', { name: 'Fund the wallet' })).toHaveAttribute(
      'href',
      '/wallet/settings#funding',
    )
    const elsewhere = screen.getByRole('region', { name: 'Elsewhere' })
    expect(within(elsewhere).queryByRole('link')).not.toBeInTheDocument()
  })

  it('halted banner links to the one resume form in settings', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json(OVERVIEW_HALTED) })
    const banner = within(await screen.findByRole('region', { name: 'Reconciliation halted' }))
    expect(banner.getByText(/rpc_mismatch/)).toBeInTheDocument()
    expect(screen.getAllByRole('region', { name: 'Reconciliation halted' })).toHaveLength(1)
    expect(banner.queryByRole('button')).not.toBeInTheDocument()
    expect(banner.getByRole('link', { name: 'Resume reconciliation' })).toHaveAttribute(
      'href',
      '/wallet/settings#reconciliation',
    )
  })

  it('reader sees the halted banner without the resume action', async () => {
    renderAt(PAGE, { [OVERVIEW]: () => json({ ...OVERVIEW_HALTED, can_control: false }) })
    const banner = within(await screen.findByRole('region', { name: 'Reconciliation halted' }))
    expect(banner.queryByRole('button')).not.toBeInTheDocument()
    expect(banner.queryByRole('link', { name: 'Resume reconciliation' })).not.toBeInTheDocument()
    expect(banner.getByRole('link', { name: 'Open reconciliation settings' })).toHaveAttribute(
      'href',
      '/wallet/settings#reconciliation',
    )
  })
})
