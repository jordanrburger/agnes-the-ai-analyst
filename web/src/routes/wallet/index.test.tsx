import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import type { Bootstrap } from '../../bootstrap'
import { WALLET_SECTIONS } from '../../features/wallet/shell/nav'
import {
  ADA,
  BALANCE_SHORTFALL,
  LOW_BALANCE,
  OVERVIEW_HALTED,
  OVERVIEW_V2 as OVERVIEW,
  PURCHASE,
  PURCHASE_PAGE,
  RESEARCH_AGENT,
} from '../../features/wallet/testing/fixtures'
import {
  bodyOf,
  handle,
  json,
  renderAt,
  requestsTo,
  stubFetch,
  type Handler,
} from '../../features/wallet/testing/harness'
import { createAppRouter } from '../../router'

type S = components['schemas']

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-10-04T12:00:00Z'))
})

afterEach(() => vi.useRealTimers())

stubFetch()

const PAGE = '/wallet'

describe('wallet sections', () => {
  it('the current section reads in body text, not the ink meant for a filled button', async () => {
    renderAt(PAGE)
    const nav = await screen.findByRole('navigation', { name: 'Wallet sections' })
    const current = within(nav).getByRole('link', { name: 'Overview' })
    expect(current).toHaveAttribute('aria-current', 'page')
    expect(current.style.color).toBe('var(--ds-text-primary)')
  })

  it('each section has its own URL', async () => {
    renderAt(PAGE)
    const nav = await screen.findByRole('navigation', { name: 'Wallet sections' })
    const hrefs = Object.fromEntries(
      within(nav)
        .getAllByRole('link')
        .map((a) => [a.textContent, a.getAttribute('href')]),
    )
    expect(hrefs).toEqual({
      Overview: '/wallet',
      Purchases: '/wallet/purchases',
      Reconciliation: '/wallet/reconciliation',
      Allowances: '/wallet/allowances',
      Mandates: '/wallet/mandates',
      Merchants: '/wallet/merchants',
      Access: '/wallet/access',
      Notices: '/wallet/notices',
      Settings: '/wallet/settings',
    })
  })

  it('nav marks the current section', async () => {
    renderAt('/wallet/notices')
    const nav = await screen.findByRole('navigation', { name: 'Wallet sections' })
    expect(within(nav).getByRole('link', { name: 'Notices' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(nav).getByRole('link', { name: 'Overview' })).not.toHaveAttribute('aria-current')
  })

  it('a deep link opens that section', async () => {
    renderAt('/wallet/merchants')
    expect(await screen.findByText('Example API')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Agent Wallet' })).toBeInTheDocument()
    expect(screen.queryByText('Balance and spend')).toBeNull()
  })
})

describe('WalletPage overview', () => {
  const metric = (name: string) => screen.findByRole('region', { name })

  it('labels every metric with its definition', async () => {
    renderAt(PAGE)
    for (const label of [
      'Chain balance',
      'Available to spend',
      'Pending Purchases',
      'Signed, not settled',
      'Settled today',
      'Settled this month',
      'Wallet Reconciliation',
    ]) {
      expect(await screen.findByRole('button', { name: label })).toHaveAttribute(
        'aria-expanded',
        'false',
      )
    }
    fireEvent.click(screen.getByRole('button', { name: 'Pending Purchases' }))
    expect(
      screen.getByText(/Purchases reserved or signed but neither settled nor released/),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'More about this figure' })).toHaveAttribute(
      'href',
      '/documentation/agent-wallet#pending-purchases',
    )
  })

  it('shows every figure with its time basis', async () => {
    renderAt(PAGE)
    const balance = await metric('Chain balance')
    expect(within(balance).getByText('$125.50')).toBeInTheDocument()
    expect(
      within(balance).getByText('Read from the chain 2026-10-04 10:00:00 UTC'),
    ).toBeInTheDocument()
    const available = await metric('Available to spend')
    expect(within(available).getByText('$120.25')).toBeInTheDocument()
    expect(
      within(available).getByText('From the ledger, as of 2026-10-04 10:00:00 UTC'),
    ).toBeInTheDocument()
    const today = await metric('Settled today')
    expect(within(today).getByText('$1.25')).toBeInTheDocument()
    expect(within(today).getByText('By purchase date, UTC')).toBeInTheDocument()
    const month = await metric('Settled this month')
    expect(within(month).getByText('$40.00')).toBeInTheDocument()
  })

  it('pending shows signed as a subset not a sum', async () => {
    renderAt(PAGE)
    const pending = await metric('Pending Purchases')
    expect(within(pending).getByText('$2.25')).toBeInTheDocument()
    expect(within(pending).getByText('3 purchases')).toBeInTheDocument()
    const signed = within(pending).getByRole('group', { name: 'Signed, not settled' })
    expect(within(signed).getByText(/^of which/)).toBeInTheDocument()
    expect(within(signed).getByText('$1.50')).toBeInTheDocument()
    expect(within(signed).getByText('2 purchases')).toBeInTheDocument()
    expect(screen.queryByText('$3.75')).toBeNull()
  })

  it('the truncation banner links to every unresolved notice', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW, action_truncated: true }),
    })
    const link = await screen.findByRole('link', { name: 'View unresolved notices' })
    expect(link.getAttribute('href')).toBe('/wallet/notices?status=unresolved')
  })

  it('shows the balance as unknown and keeps ledger-based available', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({
          ...OVERVIEW,
          chain: { balance_usd: null, error: 'chain_unavailable', observed_at: null },
        }),
    })
    const balance = await metric('Chain balance')
    expect(within(balance).getByText('Unknown (chain unavailable)')).toBeInTheDocument()
    expect(within(balance).queryByText('$0')).toBeNull()
    const available = await metric('Available to spend')
    expect(within(available).getByText('$120.25')).toBeInTheDocument()
  })

  it('available is unknown without a ledger', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({
          ...OVERVIEW,
          current: {
            ...OVERVIEW.current,
            ledger_balance_usd: null,
            ledger_unknown_reason: 'no_journal_entries',
            available_usd: null,
          },
        }),
    })
    const available = await metric('Available to spend')
    expect(within(available).getByText('Unknown (no ledger entries yet)')).toBeInTheDocument()
    expect(within(available).queryByText(/\$0/)).toBeNull()
  })

  it('shows reconciliation status before the block', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED),
    })
    const recon = await metric('Wallet Reconciliation')
    expect(within(recon).getByText('Halted')).toBeInTheDocument()
    expect(within(recon).getByText('Reason: RPC mismatch')).toBeInTheDocument()
    expect(within(recon).getByText('Last checked 2026-10-04 09:00:00 UTC')).toBeInTheDocument()
    const technical = within(recon).getByText('Technical details')
    expect(technical.closest('details')).not.toHaveAttribute('open')
    expect(within(recon).getByText('Scanned up to block 123400')).toBeInTheDocument()
  })

  it('metrics drill into filtered purchases', async () => {
    renderAt(PAGE)
    expect(await screen.findByRole('link', { name: 'View pending purchases' })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=reserved&state=signed',
    )
    expect(screen.getByRole('link', { name: 'View signed purchases' })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=signed',
    )
    expect(screen.getByRole('link', { name: "View today's settled purchases" })).toHaveAttribute(
      'href',
      '/wallet/purchases?state=settled&since=2026-10-04',
    )
    expect(
      screen.getByRole('link', { name: "View this month's settled purchases" }),
    ).toHaveAttribute('href', '/wallet/purchases?state=settled&since=2026-10-01')
    expect(screen.getByRole('link', { name: 'Explain the balance' })).toHaveAttribute(
      'href',
      '/wallet/reconciliation',
    )
    expect(screen.getByRole('link', { name: 'Open reconciliation' })).toHaveAttribute(
      'href',
      '/wallet/reconciliation',
    )
  })

  it('places funding guidance on the overview', async () => {
    renderAt(PAGE)
    const funding = await screen.findByRole('region', { name: 'Fund the wallet' })
    expect(within(funding).getByText('Send USDC on Base Sepolia')).toBeInTheDocument()
    expect(within(funding).getByRole('button', { name: 'Copy address' })).toBeInTheDocument()
  })

  it('no wallet explains provisioning', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/overview': () =>
        json({ detail: { code: 'wallet_not_provisioned' } }, 404),
    })
    expect(
      await screen.findByText('No Agent Wallet is provisioned on this instance.'),
    ).toBeInTheDocument()
    expect(screen.getByText(/agnes admin wallet key generate/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'How to set up the Agent Wallet' })).toHaveAttribute(
      'href',
      '/documentation/agent-wallet#for-finance-and-admins',
    )
  })

  it('shows a halted banner that links to the resume form', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_HALTED) })
    const banner = within(await screen.findByRole('region', { name: 'Reconciliation halted' }))
    expect(screen.queryByRole('button', { name: 'Resume reconciliation' })).toBeNull()
    expect(banner.getByRole('link', { name: 'Resume reconciliation' })).toHaveAttribute(
      'href',
      '/wallet/settings#reconciliation',
    )
  })
})

const LOW_BALANCE_NOTICE = {
  source: 'notice',
  key: 'notice:n1',
  incident_key: 'low_balance:wallet:w1',
  notice_id: 'n1',
  kind: 'wallet.low_balance',
  severity: 'warning',
  status: 'open',
  title: 'Balance low',
  message: 'The Agent Wallet holds 2.00 USD, below 10.00 USD.',
  workflow: 'condition',
  resolved_automatically: false,
  created_at: '2026-10-04T08:00:00Z',
  acknowledged_by: null,
  acknowledged_at: null,
  resolved_by: null,
  resolved_at: null,
  related: null,
} satisfies S['NoticeItemView']

const UNRESOLVED_NOTICE = {
  ...LOW_BALANCE_NOTICE,
  key: 'notice:n2',
  incident_key: 'purchase.unresolved:purchase:p9',
  notice_id: 'n2',
  kind: 'purchase.unresolved',
  severity: 'urgent',
  title: 'Purchase p9 unresolved',
  created_at: '2026-10-04T07:00:00Z',
} satisfies S['NoticeItemView']

const OUTFLOW_NOTICE = {
  ...LOW_BALANCE_NOTICE,
  key: 'notice:n3',
  incident_key: 'wallet.outflow_unexplained:wallet:w1',
  notice_id: 'n3',
  kind: 'wallet.outflow_unexplained',
  severity: 'urgent',
  title: 'Unexplained outflow',
  created_at: '2026-10-04T06:00:00Z',
} satisfies S['NoticeItemView']

const WITH_QUEUE = {
  ...OVERVIEW,
  action_items: [LOW_BALANCE, LOW_BALANCE_NOTICE, UNRESOLVED_NOTICE, OUTFLOW_NOTICE],
} satisfies S['WalletOverview']

const TREND = {
  basis: 'reservation',
  timezone: 'UTC',
  as_of: '2026-10-04T10:00:00Z',
  since: '2026-10-02',
  until: '2026-10-05',
  previous_since: '2026-09-29',
  previous_until: '2026-10-02',
  days: [
    { day: '2026-10-02', settled_usd: '1.50', pending_usd: '0' },
    { day: '2026-10-03', settled_usd: '0', pending_usd: '0' },
    { day: '2026-10-04', settled_usd: '0.000001', pending_usd: '0.75' },
  ],
  total_usd: '1.500001',
  pending_total_usd: '0.75',
  previous_total_usd: '1.00',
  change_pct: '50.0',
  current_period_complete: true,
  recorded_basis_entries: null,
  previous_recorded_basis_entries: null,
  reconciled_through_block: null,
  scan_checked_at: null,
} satisfies S['SpendTrend']

const CHAIN_TREND = {
  ...TREND,
  basis: 'chain',
  days: TREND.days.map((d) => ({ ...d, pending_usd: null })),
  pending_total_usd: null,
  recorded_basis_entries: 2,
  previous_recorded_basis_entries: 0,
  reconciled_through_block: 1234,
  scan_checked_at: '2026-10-04T09:00:00Z',
} satisfies S['SpendTrend']

type Dimension = S['TopSpend']['dimension']

function topOf(dimension: Dimension): S['TopSpend'] {
  const ref =
    dimension === 'merchant'
      ? { merchant: { id: 'mer1', origin: 'https://api.example.com', display_name: 'Example API' } }
      : dimension === 'person'
        ? { person: ADA }
        : { agent: RESEARCH_AGENT }
  return {
    dimension,
    basis: 'reservation',
    timezone: 'UTC',
    as_of: '2026-10-04T10:00:00Z',
    since: '2026-09-05',
    until: '2026-10-05',
    order_by: ['settled_desc', 'pending_desc', 'id_asc'],
    rows: [{ ...ref, settled_usd: '12.00', pending_usd: '0.50', purchase_count: 4 }],
  }
}

function workspace(overrides: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    'GET /api/v1/wallet/finance/trend': (req) =>
      json(new URL(req.url).searchParams.get('basis') === 'chain' ? CHAIN_TREND : TREND),
    'GET /api/v1/wallet/finance/top': (req) =>
      json(topOf(new URL(req.url).searchParams.get('dimension') as Dimension)),
    ...overrides,
  }
}

async function queueItem(name: string) {
  const queue = await screen.findByRole('region', { name: 'Needs action' })
  return within(queue).findByRole('listitem', { name })
}

describe('overview attention queue', () => {
  it('nests notices under the live condition with the same incident', async () => {
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_QUEUE) }))
    const live = await queueItem('Agent Wallet balance is low')
    expect(within(live).getByRole('listitem', { name: 'Low balance' })).toBeInTheDocument()
    expect(within(live).queryByRole('listitem', { name: 'Unresolved purchase' })).toBeNull()
    expect(await queueItem('Unresolved purchase')).toBeInTheDocument()
  })

  it('live conditions have no acknowledge', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () => json({ ...OVERVIEW, action_items: [LOW_BALANCE] }),
      }),
    )
    const live = await queueItem('Agent Wallet balance is low')
    expect(within(live).queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(within(live).queryByRole('button', { name: 'Resolve' })).toBeNull()
    expect(within(live).getByRole('link', { name: 'Fund the wallet' })).toHaveAttribute(
      'href',
      '/wallet/settings#funding',
    )
  })

  it('shows a balance shortfall in the queue while reconciliation is halted', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({
            ...OVERVIEW_HALTED,
            balance_check: {
              status: 'shortfall',
              shortfall_usd: '12.5',
              block: 123460,
              observed_at: '2026-10-04T12:00:00Z',
              unknown_reason: null,
            },
            action_items: [BALANCE_SHORTFALL, ...OVERVIEW_HALTED.action_items],
          }),
      }),
    )
    const live = await queueItem('12.5 USD below the amount Agnes can account for')
    expect(within(live).getByRole('link', { name: 'Open reconciliation' })).toHaveAttribute(
      'href',
      '/wallet/reconciliation',
    )
    expect(within(live).queryByRole('button', { name: 'Acknowledge' })).toBeNull()
  })

  it('acknowledging a notice keeps its live condition visible', async () => {
    let current: S['WalletOverview'] = WITH_QUEUE
    const acknowledged = {
      ...LOW_BALANCE_NOTICE,
      status: 'acknowledged',
      acknowledged_by: ADA,
      acknowledged_at: '2026-10-04T10:05:00Z',
    } satisfies S['NoticeItemView']
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () => json(current),
        'PUT /api/v1/wallet/notices/n1/acknowledgement': () => {
          current = {
            ...WITH_QUEUE,
            action_items: [LOW_BALANCE, acknowledged, UNRESOLVED_NOTICE, OUTFLOW_NOTICE],
          }
          return json({ before: {}, after: {}, after_is_current: true })
        },
      }),
    )
    const notice = await queueItem('Low balance')
    fireEvent.click(within(notice).getByRole('button', { name: 'Acknowledge' }))
    await waitFor(() =>
      expect(requestsTo('PUT', '/api/v1/wallet/notices/n1/acknowledgement')).toHaveLength(1),
    )
    await waitFor(async () =>
      expect(within(await queueItem('Low balance')).getByText(/Acknowledged by/)).toBeVisible(),
    )
    const after = await queueItem('Low balance')
    expect(within(after).getByText('Ada Lovelace')).toBeInTheDocument()
    expect(within(after).getByText(/2026-10-04 10:05:00 UTC/)).toBeInTheDocument()
    expect(within(after).queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(await queueItem('Agent Wallet balance is low')).toBeInTheDocument()
  })

  it('resolving one incident leaves others', async () => {
    let current: S['WalletOverview'] = WITH_QUEUE
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () => json(current),
        'PUT /api/v1/wallet/notices/n2/resolution': () => {
          current = {
            ...WITH_QUEUE,
            action_items: [LOW_BALANCE, LOW_BALANCE_NOTICE, OUTFLOW_NOTICE],
          }
          return json({ before: {}, after: {}, after_is_current: true })
        },
      }),
    )
    const notice = await queueItem('Unresolved purchase')
    fireEvent.click(within(notice).getByRole('button', { name: 'Resolve' }))
    const dialog = await screen.findByRole('dialog', { name: 'Resolve notice' })
    const confirm = within(dialog).getByRole('button', { name: 'Resolve notice' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('What was done (required)'), {
      target: { value: 'Settled on chain after RPC recovery' },
    })
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(requestsTo('PUT', '/api/v1/wallet/notices/n2/resolution')).toHaveLength(1),
    )
    expect(await bodyOf('PUT', '/api/v1/wallet/notices/n2/resolution')).toEqual({
      note: 'Settled on chain after RPC recovery',
    })
    await waitFor(() =>
      expect(
        within(screen.getByRole('region', { name: 'Needs action' })).queryByRole('listitem', {
          name: 'Unresolved purchase',
        }),
      ).toBeNull(),
    )
    expect(await queueItem('Unexplained outflow')).toBeInTheDocument()
    expect(await queueItem('Low balance')).toBeInTheDocument()
  })

  it('reader sees the queue without actions', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({ ...WITH_QUEUE, can_control: false, can_manage_notices: false }),
      }),
    )
    expect(await queueItem('Unresolved purchase')).toBeInTheDocument()
    const queue = within(screen.getByRole('region', { name: 'Needs action' }))
    expect(queue.queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(queue.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })

  it('an empty queue says nothing needs action', async () => {
    renderAt(PAGE, workspace())
    const queue = within(await screen.findByRole('region', { name: 'Needs action' }))
    expect(queue.getByText('Nothing needs action.')).toBeInTheDocument()
  })

  it('offers Explain this on needs-action items when chat is available', async () => {
    renderWithChat(workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_QUEUE) }))
    const live = await queueItem('Agent Wallet balance is low')
    const [link] = within(live).getAllByRole('link', { name: 'Explain this' })
    const href = link?.getAttribute('href') ?? ''
    expect(href).toMatch(/^\/chat\?q=/)
    expect(decodeURIComponent(href)).not.toContain('Balance on chain is below')
  })

  it('hides Explain this without chat', async () => {
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_QUEUE) }))
    const live = await queueItem('Agent Wallet balance is low')
    expect(within(live).queryByRole('link', { name: 'Explain this' })).toBeNull()
  })
})

const MERCHANT_NOTICE = {
  ...LOW_BALANCE_NOTICE,
  key: 'notice:n7',
  incident_key: 'notice:merchant.new:merchant:m1',
  related: { type: 'merchant', id: 'm1', href: '/wallet/merchants/m1' },
  notice_id: 'n7',
  kind: 'merchant.new',
  severity: 'warning',
  workflow: 'activity',
  title: 'New merchant paid',
  message: 'Agent Ada Bot paid shop.example for the first time.',
} satisfies S['NoticeItemView']

const TOPUP_NOTICE = {
  ...LOW_BALANCE_NOTICE,
  key: 'notice:n8',
  incident_key: 'notice:wallet.topup:tx:t1',
  notice_id: 'n8',
  kind: 'wallet.topup',
  severity: 'info',
  workflow: 'activity',
  status: 'resolved',
  title: 'Top-up',
  message: '100.00 USD arrived.',
  resolved_at: '2026-10-04T09:00:00Z',
  resolved_automatically: true,
} satisfies S['NoticeItemView']

const WITH_ACTIVITY = {
  ...OVERVIEW,
  activity_items: [MERCHANT_NOTICE, TOPUP_NOTICE],
} satisfies S['WalletOverview']

async function activityItem(name: string) {
  const section = await screen.findByRole('region', { name: 'Recent activity' })
  return within(section).findByRole('listitem', { name })
}

describe('overview lanes', () => {
  it('orders the sections: money, funding, spend, where it went, recent activity last', async () => {
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_ACTIVITY) }))
    await activityItem('Top-up')
    const order = [
      'Money in the wallet',
      'Funding',
      'Daily spend',
      'Where the money went',
      'Recent activity',
    ]
    const headings = Array.from(document.querySelectorAll('h2, h3')).map((h) => h.textContent)
    const indexes = order.map((name) => headings.findIndex((t) => t === name))
    expect(indexes.every((i) => i >= 0)).toBe(true)
    expect([...indexes].sort((a, b) => a - b)).toEqual(indexes)
  })

  it('renders activity below the money section without ack or resolve', async () => {
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_ACTIVITY) }))
    const topup = await activityItem('Top-up')
    expect(within(topup).getByText('100.00 USD arrived.')).toBeInTheDocument()
    expect(within(topup).queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(within(topup).queryByRole('button', { name: 'Resolve' })).toBeNull()
    const merchant = await activityItem('New merchant paid')
    expect(within(merchant).queryByRole('button', { name: 'Acknowledge' })).toBeNull()
    expect(within(merchant).queryByRole('button', { name: 'Resolve' })).toBeNull()
    const money = screen.getByRole('heading', { name: 'Money in the wallet' })
    const activity = screen.getByRole('region', { name: 'Recent activity' })
    expect(money.compareDocumentPosition(activity) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('shows the automatic resolver', async () => {
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/overview': () => json(WITH_ACTIVITY) }))
    const topup = await activityItem('Top-up')
    expect(within(topup).getByText('Agnes (automatic)')).toBeInTheDocument()
  })

  it('marks a new merchant reviewed through the resolve endpoint', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () => json(WITH_ACTIVITY),
        'PUT /api/v1/wallet/notices/n7/resolution': () =>
          json({ before: {}, after: {}, after_is_current: true }),
      }),
    )
    const merchant = await activityItem('New merchant paid')
    expect(within(merchant).getByRole('link', { name: 'Block future purchases' })).toHaveAttribute(
      'href',
      '/wallet/merchants/m1',
    )
    fireEvent.click(within(merchant).getByRole('button', { name: 'Mark reviewed' }))
    await waitFor(() =>
      expect(requestsTo('PUT', '/api/v1/wallet/notices/n7/resolution')).toHaveLength(1),
    )
    expect(await bodyOf('PUT', '/api/v1/wallet/notices/n7/resolution')).toEqual({
      note: 'Reviewed',
    })
  })

  it('shows who reviewed a resolved merchant notice and hides Mark reviewed', async () => {
    const reviewed = { ...MERCHANT_NOTICE, status: 'resolved', resolved_by: ADA }
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({ ...OVERVIEW, can_control: true, activity_items: [reviewed] }),
      }),
    )
    const merchant = await activityItem('New merchant paid')
    expect(within(merchant).getByText(/Reviewed by/)).toBeInTheDocument()
    expect(within(merchant).getByText('Ada Lovelace')).toBeInTheDocument()
    expect(within(merchant).queryByRole('button', { name: 'Mark reviewed' })).toBeNull()
    expect(
      within(merchant).getByRole('link', { name: 'Block future purchases' }),
    ).toBeInTheDocument()
  })

  it('gates the merchant actions by role', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({ ...WITH_ACTIVITY, can_control: false, can_manage_notices: true }),
      }),
    )
    const merchant = await activityItem('New merchant paid')
    expect(within(merchant).getByRole('button', { name: 'Mark reviewed' })).toBeInTheDocument()
    expect(within(merchant).queryByRole('link', { name: 'Block future purchases' })).toBeNull()
  })

  it('hides Mark reviewed without notice management', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({ ...WITH_ACTIVITY, can_control: true, can_manage_notices: false }),
      }),
    )
    const merchant = await activityItem('New merchant paid')
    expect(within(merchant).queryByRole('button', { name: 'Mark reviewed' })).toBeNull()
    expect(
      within(merchant).getByRole('link', { name: 'Block future purchases' }),
    ).toBeInTheDocument()
  })

  it('hints when a lane is truncated', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({
            ...WITH_QUEUE,
            action_truncated: true,
            activity_items: [TOPUP_NOTICE],
            activity_truncated: true,
          }),
      }),
    )
    const needs = await screen.findByRole('region', { name: 'Needs action' })
    expect(within(needs).getByText(/Showing the latest 4/)).toBeInTheDocument()
    const activity = screen.getByRole('region', { name: 'Recent activity' })
    expect(within(activity).getByText(/Showing the latest 1/)).toBeInTheDocument()
    expect(within(activity).getByRole('link', { name: 'View all notices' })).toHaveAttribute(
      'href',
      '/wallet/notices',
    )
  })

  it('falls back to the kind description without a message', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/overview': () =>
          json({ ...OVERVIEW, activity_items: [{ ...TOPUP_NOTICE, message: '' }] }),
      }),
    )
    const topup = await activityItem('Top-up')
    expect(within(topup).getByText('USDC arrived in the Agent Wallet.')).toBeInTheDocument()
  })
})

describe('overview spend trend', () => {
  it('chart has a table fallback', async () => {
    renderAt(PAGE, workspace())
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    expect(await within(trend).findByRole('img', { name: /Daily spend/ })).toBeInTheDocument()
    const table = within(trend).getByRole('table', { name: /Daily spend/ })
    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(4)
    const [, , quiet, today] = rows.map((row) => within(row))
    expect(today?.getByText('2026-10-04')).toBeInTheDocument()
    expect(today?.getByText('$0.000001')).toBeInTheDocument()
    expect(today?.getByText('$0.75')).toBeInTheDocument()
    expect(quiet?.getAllByText('$0')).toHaveLength(2)
  })

  it('discloses the date basis and the comparable period', async () => {
    renderAt(PAGE, workspace())
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    expect(
      await within(trend).findByText(/By purchase date \(reservation\), UTC/),
    ).toBeInTheDocument()
    expect(within(trend).getByText('Settled, 2026-10-02 to 2026-10-04')).toBeInTheDocument()
    expect(within(trend).getByText('Previous period, 2026-09-29 to 2026-10-01')).toBeInTheDocument()
    expect(within(trend).getByText('+50.0%')).toBeInTheDocument()
    expect(within(trend).getByText('$1.500001')).toBeInTheDocument()
  })

  it('basis toggle refetches', async () => {
    renderAt(PAGE, workspace())
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    await within(trend).findByText(/By purchase date \(reservation\), UTC/)
    fireEvent.click(within(trend).getByRole('radio', { name: 'Chain date' }))
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/v1/wallet/finance/trend').map((r) =>
          new URL(r.url).searchParams.get('basis'),
        ),
      ).toEqual(['reservation', 'chain']),
    )
    expect(await within(trend).findByText(/By chain date \(block time\), UTC/)).toBeInTheDocument()
    expect(within(trend).getByText(/2 settlements dated by recording time/)).toBeInTheDocument()
    expect(
      within(trend).getByText(/Reconciled through block 1234, checked 2026-10-04T09:00:00Z/),
    ).toBeInTheDocument()
    const table = within(trend).getByRole('table', { name: /Daily spend/ })
    expect(within(table).getAllByText('Not counted by chain date').length).toBeGreaterThan(0)
  })

  it('a period that includes today labels the change so far', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/finance/trend': () =>
          json({ ...TREND, current_period_complete: false }),
      }),
    )
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    expect(await within(trend).findByText('Change so far vs previous period')).toBeInTheDocument()
    expect(within(trend).queryByText(/Reconciled through block/)).toBeNull()
  })

  it('change shows unknown without a previous period', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/finance/trend': () =>
          json({ ...TREND, previous_total_usd: '0', change_pct: null }),
      }),
    )
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    expect(
      await within(trend).findByText('Unknown (no spend in the previous period)'),
    ).toBeInTheDocument()
    expect(within(trend).queryByText(/0\.0%/)).toBeNull()
  })

  it('a failed trend is unknown, not zero', async () => {
    renderAt(
      PAGE,
      workspace({
        'GET /api/v1/wallet/finance/trend': () => json({ detail: { code: 'boom' } }, 500),
      }),
    )
    const trend = await screen.findByRole('region', { name: 'Daily spend' })
    expect(await within(trend).findByText(/Spend trend unknown/)).toBeInTheDocument()
    expect(within(trend).queryByText('$0')).toBeNull()
  })
})

describe('overview top spend', () => {
  it('top lists link to filtered purchases', async () => {
    renderAt(PAGE, workspace())
    const merchants = await screen.findByRole('region', { name: 'Top merchants' })
    expect(await within(merchants).findByRole('link', { name: 'Example API' })).toHaveAttribute(
      'href',
      '/wallet/purchases?merchant=mer1&since=2026-09-05&until=2026-10-04&state=settled&state=signed&state=reserved',
    )
    const people = screen.getByRole('region', { name: 'Top people' })
    expect(await within(people).findByRole('link', { name: 'Ada Lovelace' })).toHaveAttribute(
      'href',
      '/wallet/purchases?user=user-ada&since=2026-09-05&until=2026-10-04&state=settled&state=signed&state=reserved',
    )
    const agents = screen.getByRole('region', { name: 'Top agents' })
    expect(await within(agents).findByRole('link', { name: 'Research agent' })).toHaveAttribute(
      'href',
      '/wallet/purchases?agent=agent-research&since=2026-09-05&until=2026-10-04&state=settled&state=signed&state=reserved',
    )
    expect(within(agents).getByText('$12.00')).toBeInTheDocument()
    expect(within(agents).getByText('4 purchases')).toBeInTheDocument()
  })

  it('largest purchases are ordered by amount descending', async () => {
    const page = {
      ...PURCHASE_PAGE,
      purchases: [
        { ...PURCHASE, id: 'p-small', amount_usd: '0.50' },
        { ...PURCHASE, id: 'p-big', amount_usd: '12.000001' },
        { ...PURCHASE, id: 'p-mid', amount_usd: '9.99' },
      ],
    } satisfies S['FinancePurchasePage']
    renderAt(PAGE, workspace({ 'GET /api/v1/wallet/finance/purchases': () => json(page) }))
    const largest = await screen.findByRole('region', { name: 'Largest purchases' })
    await within(largest).findByText('$12.000001')
    const links = within(largest)
      .getAllByRole('link')
      .map((a) => a.getAttribute('href'))
      .filter((href) => href?.startsWith('/wallet/purchases/'))
    expect(links).toEqual([
      '/wallet/purchases/p-big',
      '/wallet/purchases/p-mid',
      '/wallet/purchases/p-small',
    ])
    const [request] = requestsTo('GET', '/api/v1/wallet/finance/purchases')
    const query = new URL(request?.url ?? 'http://localhost').searchParams
    expect(query.get('sort')).toBe('amount')
    expect(query.get('order')).toBe('desc')
    expect(query.get('limit')).toBe('5')
  })
})

function renderWithChat(overrides: Record<string, Handler>) {
  handle('GET', '/api/v1/wallet/finance/purchases', () => json(PURCHASE_PAGE))
  for (const [key, fn] of Object.entries(overrides)) {
    const [method = '', path = ''] = key.split(' ')
    handle(method, path, fn)
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true, can_chat: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PAGE,
    routes: WALLET_SECTIONS.map((s) => ({ path: s.path, spa: true })),
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PAGE] }))
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}
