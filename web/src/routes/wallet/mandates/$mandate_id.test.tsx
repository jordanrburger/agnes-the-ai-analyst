import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ADA, EXPOSURE, MANDATE, OVERVIEW_READER } from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  requestsTo,
  stubFetch,
  type Handler,
} from '../../../features/wallet/testing/harness'
import {
  chooseHeaderItem,
  expectEntityHeader,
  expectNoHeaderMenu,
  openHeaderMenu,
  renderDetail,
  section,
} from '../../../features/wallet/detail/testing'

stubFetch()

const PAGE = '/wallet/mandates/m1'
const DETAIL = '/api/v1/wallet/finance/mandates/m1'
const TITLE = 'Research agent for Ada Lovelace'
const REVOKED = {
  ...MANDATE,
  status: 'revoked',
  mandate_remaining_usd: null,
  revoked_by: ADA,
  revoked_at: '2026-10-04T10:02:00Z',
  revoke_reason: 'Runaway spending',
}

function render(overrides: Record<string, Handler> = {}, path = PAGE) {
  return renderDetail(path, { [`GET ${DETAIL}`]: () => json(MANDATE), ...overrides })
}

describe('/wallet/mandates/$mandate_id', () => {
  it('renders from its id', async () => {
    render()
    expect(await screen.findByRole('heading', { level: 1, name: TITLE })).toBeTruthy()
    expect(document.querySelector('.page-header__eyebrow')?.textContent).toBe('Spending mandate')
    expect(document.querySelector('.page-header__subtitle')?.textContent).toBe('Market research')
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Active')
    expectEntityHeader(/Spending Mandates people gave/)
    expect(section('facts').queryByText('Status')).toBeNull()
    expect(section('facts').queryByRole('button', { name: /Revoke/ })).toBeNull()
    expect(
      within(await openHeaderMenu(TITLE)).getByRole('menuitem', { name: 'Revoke mandate' }),
    ).toBeTruthy()
    const task = section('task')
    expect(task.getByText('Market research')).toBeTruthy()
    expect(task.getByText('Stated by the agent')).toBeTruthy()
    const usage = section('usage')
    expect(usage.getByText('This month')).toBeTruthy()
    expect(usage.getByText('2026-10-01 – 2026-10-31 UTC')).toBeTruthy()
    expect(usage.getByText('$2.75')).toBeTruthy()
    const limits = section('limits')
    expect(limits.getByText('Allowance left today')).toBeTruthy()
    expect(limits.getByText('$120.25')).toBeTruthy()
    expect(limits.getByText(/not guaranteed spending power/)).toBeTruthy()
    expect(section('facts').getByRole('link', { name: 'Ada Lovelace' }).getAttribute('href')).toBe(
      '/wallet/allowances/user-ada',
    )
  })

  it('shows the payment window for newly signed payments', async () => {
    render()
    await screen.findByRole('heading', { level: 1, name: TITLE })
    const usage = section('usage')
    expect(usage.getByText('For newly signed payments: up to 15 min')).toBeTruthy()
    expect(usage.getByText(/can collect a signed payment until its window ends/)).toBeTruthy()
  })

  it('says the payment window is misconfigured instead of showing a number', async () => {
    render({
      [`GET ${DETAIL}`]: () =>
        json({
          ...MANDATE,
          authorization_ceiling_seconds: null,
          authorization_ceiling_error: 'invalid',
        }),
    })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    expect(section('usage').getByText(/For newly signed payments: misconfigured/)).toBeTruthy()
  })

  it('shows an unknown wallet balance as unknown, never zero', async () => {
    render({
      [`GET ${DETAIL}`]: () =>
        json({
          ...MANDATE,
          effective_limits: { ...MANDATE.effective_limits, wallet_available_usd: null },
        }),
    })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    expect(
      section('limits').getByText('Unknown, the wallet has no ledger entries yet'),
    ).toBeTruthy()
  })

  it('shows its purchases', async () => {
    render()
    await screen.findByRole('heading', { level: 1, name: TITLE })
    const purchases = section('purchases')
    expect(await purchases.findByText('$0.50')).toBeTruthy()
    expect(purchases.getByRole('link', { name: 'View all purchases' }).getAttribute('href')).toBe(
      '/wallet/purchases?mandate=m1',
    )
    const req = requestsTo('GET', '/api/v1/wallet/finance/purchases')[0]
    expect(new URL(req!.url).searchParams.get('mandate_id')).toBe('m1')
  })

  it('offers the narrowest control with exposure after', async () => {
    let reads = 0
    render({
      [`GET ${DETAIL}`]: () => {
        reads += 1
        return json(MANDATE)
      },
      [`PUT ${DETAIL}/revocation`]: () =>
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
            revoke_reason: 'Runaway spending',
            revoked_at: '2026-10-04T10:02:00Z',
            revoked_by: ADA,
          },
          exposure_before: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.45' },
          exposure: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.40' },
          after_is_current: true,
        }),
    })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    await chooseHeaderItem(TITLE, 'Revoke mandate')
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('$1.50')).toBeTruthy()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Runaway spending' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Revoke mandate' }))
    const shown = within(await screen.findByRole('dialog', { name: 'Mandate revoked' }))
    expect(shown.getByText('Remaining Exposure after the action')).toBeTruthy()
    expect(shown.getByText('$0.40')).toBeTruthy()
    expect(await bodyOf('PUT', `${DETAIL}/revocation`)).toEqual({ reason: 'Runaway spending' })
    await waitFor(() => expect(reads).toBeGreaterThan(1))
  })

  it('after a revoke the page shows the mandate revoked and offers no control', async () => {
    let revoked = false
    render({
      [`GET ${DETAIL}`]: () => json(revoked ? REVOKED : MANDATE),
      [`PUT ${DETAIL}/revocation`]: () => {
        revoked = true
        return json({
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
            revoke_reason: 'Runaway spending',
            revoked_at: '2026-10-04T10:02:00Z',
            revoked_by: ADA,
          },
          exposure_before: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.45' },
          exposure: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.40' },
          after_is_current: true,
        })
      },
    })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Active')
    await chooseHeaderItem(TITLE, 'Revoke mandate')
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Runaway spending' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Revoke mandate' }))
    await screen.findByRole('dialog', { name: 'Mandate revoked' })
    expect(await screen.findByText('None, the mandate is revoked')).toBeTruthy()
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Revoked')
    expectNoHeaderMenu(TITLE)
  })

  it('a revoked mandate shows who revoked it and offers no control', async () => {
    render({ [`GET ${DETAIL}`]: () => json(REVOKED) })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    expect(screen.getByText('Runaway spending')).toBeTruthy()
    expect(screen.getByText('None, the mandate is revoked')).toBeTruthy()
    expectNoHeaderMenu(TITLE)
  })

  it('hides the control from a reader', async () => {
    render({ 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByRole('heading', { level: 1, name: TITLE })
    expectNoHeaderMenu(TITLE)
  })

  it('unknown id shows not found', async () => {
    render(
      {
        'GET /api/v1/wallet/finance/mandates/m404': () =>
          json({ detail: { code: 'mandate_not_found', message: 'No such mandate.' } }, 404),
      },
      '/wallet/mandates/m404',
    )
    expect(await screen.findByText('This Spending Mandate does not exist')).toBeTruthy()
  })
})
