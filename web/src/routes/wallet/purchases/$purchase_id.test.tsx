import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../../api/client'
import type { Bootstrap } from '../../../bootstrap'
import {
  ADA,
  ALLOWANCE,
  ALLOWANCES,
  DELETED_USER,
  EXPOSURE,
  MERCHANTS,
  OVERVIEW_READER,
  OVERVIEW_V2,
  PURCHASE_DETAIL,
  TX,
} from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  handle,
  json,
  requestsTo,
  stubFetch,
  type Handler,
} from '../../../features/wallet/testing/harness'
import { createAppRouter } from '../../../router'
import {
  chooseHeaderItem,
  expectEntityHeader,
  expectNoHeaderMenu,
  openHeaderMenu,
} from '../../../features/wallet/detail/testing'

stubFetch()

const DETAIL_PATH = '/api/v1/wallet/finance/purchases/p1'
const PAGE = '/wallet/purchases/p1'
const TITLE = '$0.50 to Example API'

function renderDetail(overrides: Record<string, Handler> = {}, path = PAGE) {
  handle('GET', '/api/v1/wallet/overview', () => json(OVERVIEW_V2))
  handle('GET', DETAIL_PATH, () => json(PURCHASE_DETAIL))
  handle('GET', '/api/v1/wallet/finance/exposure', () => json(EXPOSURE))
  handle('GET', '/api/v1/wallet/allowances', () => json(ALLOWANCES))
  handle('GET', '/api/v1/wallet/merchants', () => json(MERCHANTS))
  for (const [key, fn] of Object.entries(overrides)) {
    const [method = '', route = ''] = key.split(' ')
    handle(method, route, fn)
  }
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [{ path: '/wallet/purchases/{purchase_id}', spa: true }],
  }
  const router = createAppRouter(
    bootstrap,
    createApiClient('csrf-test', 'http://localhost'),
    createMemoryHistory({ initialEntries: [path] }),
  )
  return render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

function detail(overrides: Partial<typeof PURCHASE_DETAIL> | Record<string, unknown>) {
  return () => json({ ...PURCHASE_DETAIL, ...overrides })
}

async function section(name: string) {
  const heading = await screen.findByRole('heading', { name })
  const card = heading.closest('.pattern-section')
  if (!(card instanceof HTMLElement)) throw new Error(`no section ${name}`)
  return within(card)
}

describe('Wallet purchase detail', () => {
  it('deep link renders the purchase', async () => {
    renderDetail()
    expect(
      await screen.findByRole('heading', { level: 1, name: '$0.50 to Example API' }),
    ).toBeInTheDocument()
    const who = await section('Who')
    expect(who.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(who.getByText('Research agent')).toBeInTheDocument()
    expect(who.getByRole('link', { name: 'Market research' })).toHaveAttribute(
      'href',
      '/wallet/mandates?mandate=m1',
    )
    expect(who.getByText('https://api.example.com')).toBeInTheDocument()
    expect(document.querySelector('.page-header__eyebrow')?.textContent).toBe('Purchase')
    expect(document.querySelector('.page-header__subtitle')?.textContent).toBe(
      'Made by Research agent for Ada Lovelace',
    )
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Settled')
    expectEntityHeader(/Every Wallet Purchase/)
    const summary = within(document.getElementById('summary')!)
    expect(summary.getByText('$0.50')).toBeInTheDocument()
    expect(summary.queryByText('Payment State')).not.toBeInTheDocument()
    expect(summary.getByText('Response received')).toBeInTheDocument()
    const settlement = await section('Settlement evidence')
    expect(settlement.getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://basescan.org/tx/${TX}`,
    )
    expect(settlement.getByText('2026-10-02 10:00:05 UTC')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Purchases' })).toHaveAttribute(
      'href',
      '/wallet/purchases',
    )
  })

  it('links the transaction on the network of the purchase', async () => {
    renderDetail({ [`GET ${DETAIL_PATH}`]: detail({ network: 'base-sepolia' }) })
    const settlement = await section('Settlement evidence')
    expect(settlement.getByRole('link', { name: /0xbbbbbb/ })).toHaveAttribute(
      'href',
      `https://sepolia.basescan.org/tx/${TX}`,
    )
  })

  it('renders the purpose as plain text stated by the agent', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: detail({ purpose: '<b>x</b>', expected_deliverable: '<i>y</i>' }),
    })
    const purpose = await section('Purpose')
    expect(purpose.getByText('<b>x</b>')).toBeInTheDocument()
    expect(purpose.getByText('<i>y</i>')).toBeInTheDocument()
    expect(purpose.getByText(/stated by the agent/i)).toBeInTheDocument()
    expect(document.querySelector('b')).toBeNull()
  })

  it('shows a deleted funding user with the id', async () => {
    renderDetail({ [`GET ${DETAIL_PATH}`]: detail({ funding_user: DELETED_USER }) })
    const who = await section('Who')
    expect(who.getByText(/Deleted user/)).toBeInTheDocument()
    expect(who.getByText(/user-gone/)).toBeInTheDocument()
  })

  it('unrecorded times say so', async () => {
    renderDetail()
    const timeline = await section('Timeline')
    const [reserved, signed, ...rest] = timeline.getAllByRole('listitem')
    expect(rest).toHaveLength(2)
    if (!reserved || !signed) throw new Error('timeline is missing events')
    expect(within(signed).getByText('Signed')).toBeInTheDocument()
    expect(within(signed).getByText('Time not recorded')).toBeInTheDocument()
    expect(within(reserved).getByText('2026-10-02 10:00:00 UTC')).toBeInTheDocument()
  })

  it('shows only the events the purchase recorded', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: detail({
        payment_state: 'released',
        settlement: null,
        timeline: [
          { event: 'reserved', at: '2026-10-02T10:00:00Z', detail: null },
          { event: 'released', at: '2026-10-02T10:01:00Z', detail: null },
        ],
      }),
    })
    const timeline = await section('Timeline')
    expect(timeline.getAllByRole('listitem')).toHaveLength(2)
    expect(timeline.queryByText('Signed')).not.toBeInTheDocument()
    expect(timeline.queryByText('Settled on chain')).not.toBeInTheDocument()
  })

  it('technical details hold the http status', async () => {
    renderDetail()
    const technical = await section('Technical details')
    const disclosure = technical.getByText('Show technical details').closest('details')
    expect(disclosure).not.toHaveAttribute('open')
    expect(technical.getByText('HTTP status')).toBeInTheDocument()
    expect(technical.getByText('200')).toBeInTheDocument()
    expect(technical.getByText('a'.repeat(64))).toBeInTheDocument()
    expect((await section('Delivery Outcome')).queryByText('200')).not.toBeInTheDocument()
  })

  it('delivery outcome is not called success', async () => {
    renderDetail()
    const delivery = await section('Delivery Outcome')
    expect(delivery.getByText('Response received')).toBeInTheDocument()
    expect(delivery.getByText('Kept')).toBeInTheDocument()
    expect(delivery.getByText('2048 bytes')).toBeInTheDocument()
    expect(screen.queryByText(/success/i)).not.toBeInTheDocument()
  })

  it('empty 204 is a received response', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: detail({
        delivery: {
          outcome: 'response_received',
          response_status: 204,
          body_retained: false,
          body_bytes: 0,
          truncated: false,
        },
      }),
    })
    const delivery = await section('Delivery Outcome')
    expect(delivery.getByText('Response received')).toBeInTheDocument()
    expect(delivery.getByText('0 bytes')).toBeInTheDocument()
    expect(delivery.getByText('Not kept')).toBeInTheDocument()
  })

  it('released shows as released not refunded', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: detail({
        payment_state: 'released',
        settlement: null,
        tx_hash: null,
        delivery_outcome: 'no_response',
        delivery: {
          outcome: 'no_response',
          response_status: null,
          body_retained: false,
          body_bytes: null,
          truncated: false,
        },
      }),
    })
    await section('Settlement evidence')
    expect(document.querySelector('.page-header__badges')?.textContent).toBe(
      'Released, nothing paid',
    )
    expect((await section('Settlement evidence')).getByText(/Nothing was paid/)).toBeVisible()
    expect(screen.queryByText(/refund/i)).not.toBeInTheDocument()
  })

  it('revoke mandate shows the result and exposure after', async () => {
    renderDetail({
      'PUT /api/v1/wallet/finance/mandates/m1/revocation': () =>
        json({
          before: {
            id: 'm1',
            status: 'active',
            revoke_reason: null,
            revoked_at: null,
            revoked_by: null,
          },
          after: {
            id: 'm1',
            status: 'revoked',
            revoke_reason: 'Agent misbehaved',
            revoked_at: '2026-10-04T10:02:00Z',
            revoked_by: ADA,
          },
          exposure_before: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.45' },
          exposure: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.40' },
        }),
    })
    await chooseHeaderItem(TITLE, "Revoke this purchase's mandate")
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('$1.50')).toBeInTheDocument()
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/v1/wallet/finance/exposure').some(
          (r) =>
            new URL(r.url).searchParams.get('scope') === 'mandate' &&
            new URL(r.url).searchParams.get('id') === 'm1',
        ),
      ).toBe(true),
    )
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: ' Agent misbehaved ' },
    })
    const detailReads = requestsTo('GET', DETAIL_PATH).length
    fireEvent.click(dialog.getByRole('button', { name: 'Revoke mandate' }))
    const result = within(await screen.findByRole('dialog', { name: 'Mandate revoked' }))
    const before = within(
      result.getByRole('region', { name: 'Remaining Exposure before the action' }),
    )
    expect(before.getByText('$0.45')).toBeInTheDocument()
    expect(before.queryByText('$1.50')).not.toBeInTheDocument()
    expect(result.getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(result.getByText('$0.40')).toBeInTheDocument()
    expect(result.getByText('revoked')).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/finance/mandates/m1/revocation')).toEqual({
      reason: 'Agent misbehaved',
    })
    await waitFor(() => expect(requestsTo('GET', DETAIL_PATH).length).toBeGreaterThan(detailReads))
  })

  it('blocks the merchant with a reason', async () => {
    renderDetail({
      'PATCH /api/v1/wallet/merchants/mer1': () =>
        json({
          before: MERCHANTS[0],
          after: { ...MERCHANTS[0], status: 'blocked', status_reason: 'Fraud' },
          after_is_current: true,
          exposure_before: { ...EXPOSURE, scope: 'merchant', id: 'mer1' },
          exposure: { ...EXPOSURE, scope: 'merchant', id: 'mer1' },
        }),
    })
    await chooseHeaderItem(TITLE, 'Block merchant Example API')
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), { target: { value: 'Fraud' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Block merchant' }))
    expect(await screen.findByRole('dialog', { name: 'Merchant blocked' })).toBeInTheDocument()
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'blocked',
      reason: 'Fraud',
    })
  })

  it('freezes the funding user keeping the allowance limits', async () => {
    const allowance = ALLOWANCE
    const state = {
      daily_usd: allowance.daily_usd,
      monthly_usd: allowance.monthly_usd,
      frozen: false,
      frozen_at: null,
      frozen_by: null,
      frozen_reason: null,
      set_by: allowance.set_by,
    }
    renderDetail({
      'PUT /api/v1/wallet/allowances/user-ada/freeze': () =>
        json({
          before: state,
          after: { ...state, frozen: true, frozen_reason: 'Leaked token' },
          exposure_before: { ...EXPOSURE, scope: 'user', id: 'user-ada' },
          exposure: { ...EXPOSURE, scope: 'user', id: 'user-ada' },
        }),
    })
    await waitFor(() => expect(requestsTo('GET', '/api/v1/wallet/allowances')).toHaveLength(1))
    await chooseHeaderItem(TITLE, 'Freeze Ada Lovelace’s allowance')
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Leaked token' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Freeze allowance' }))
    expect(await screen.findByRole('dialog', { name: 'Funding User frozen' })).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada/freeze')).toEqual({
      frozen: true,
      reason: 'Leaked token',
    })
    expect(requestsTo('PUT', '/api/v1/wallet/allowances/user-ada')).toHaveLength(0)
  })

  it('offers no mandate revocation for an expired mandate', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: () =>
        json({
          ...PURCHASE_DETAIL,
          mandate: PURCHASE_DETAIL.mandate && { ...PURCHASE_DETAIL.mandate, status: 'expired' },
        }),
    })
    await waitFor(() => expect(requestsTo('GET', '/api/v1/wallet/allowances')).toHaveLength(1))
    const menu = within(await openHeaderMenu(TITLE))
    expect(menu.getByRole('menuitem', { name: 'Freeze Ada Lovelace’s allowance' })).toBeVisible()
    expect(
      menu.queryByRole('menuitem', { name: "Revoke this purchase's mandate" }),
    ).not.toBeInTheDocument()
  })

  it('the mandate link navigates inside the app', async () => {
    renderDetail()
    const who = await section('Who')
    const link = who.getByRole('link', { name: PURCHASE_DETAIL.mandate?.task ?? 'm1' })
    expect(fireEvent.click(link)).toBe(false)
  })

  it('containment actions need control rights', async () => {
    renderDetail({ 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await section('Who')
    expectNoHeaderMenu(TITLE)
    expect(screen.queryByRole('heading', { name: 'Stop further spending' })).not.toBeInTheDocument()
    expect(requestsTo('GET', '/api/v1/wallet/allowances')).toHaveLength(0)
  })

  it('unknown purchase shows not found', async () => {
    renderDetail({
      [`GET ${DETAIL_PATH}`]: () => json({ detail: { code: 'purchase_not_found' } }, 404),
    })
    expect(await screen.findByText('This purchase does not exist')).toBeInTheDocument()
  })
})
