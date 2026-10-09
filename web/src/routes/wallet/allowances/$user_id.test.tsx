import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  ADA,
  ALLOWANCE,
  EXPOSURE,
  GRACE,
  MANDATES,
  OVERVIEW_READER,
  PURCHASE_PAGE,
} from '../../../features/wallet/testing/fixtures'
import { bodyOf, json, requestsTo, stubFetch } from '../../../features/wallet/testing/harness'
import {
  chooseHeaderItem,
  expectEntityHeader,
  expectNoHeaderMenu,
  openHeaderMenu,
  renderDetail,
  section,
} from '../../../features/wallet/detail/testing'

stubFetch()

const EMPTY_MANDATES = { ...MANDATES, mandates: [], total: 0 }
const EMPTY_PURCHASES = { ...PURCHASE_PAGE, purchases: [], total: 0 }
const NOT_FOUND = 'No person has this id'

describe('/wallet/allowances/$user_id', () => {
  it('renders from its id', async () => {
    renderDetail('/wallet/allowances/user-ada')
    expect(await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })).toBeTruthy()
    expect(document.querySelector('.page-header__eyebrow')?.textContent).toBe('Funding user')
    expect(document.querySelector('.page-header__subtitle')?.textContent).toBe(ADA.email)
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Active')
    expectEntityHeader(/Spending Allowances: how much/)
    expect(document.getElementById('controls')).toBeNull()
    const allowance = section('allowance')
    expect(allowance.getByText('$0.50 used + $0.25 pending of $5.00')).toBeTruthy()
    expect(allowance.getByText('$4.00 used + $0.25 pending of $50.00')).toBeTruthy()
    const mandates = await waitFor(() => section('mandates'))
    expect(
      (await mandates.findByRole('link', { name: 'Market research' })).getAttribute('href'),
    ).toBe('/wallet/mandates/m1')
    expect(mandates.getByText('Stated by the agent')).toBeTruthy()
    const req = requestsTo('GET', '/api/v1/wallet/finance/mandates')[0]
    expect(new URL(req!.url).searchParams.get('user_id')).toBe('user-ada')
  })

  it('shows its purchases', async () => {
    renderDetail('/wallet/allowances/user-ada')
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    const purchases = section('purchases')
    expect(await purchases.findByText('$0.50')).toBeTruthy()
    expect(purchases.getByRole('link', { name: 'View all purchases' }).getAttribute('href')).toBe(
      '/wallet/purchases?user=user-ada',
    )
    const req = requestsTo('GET', '/api/v1/wallet/finance/purchases')[0]
    expect(new URL(req!.url).searchParams.get('user_id')).toBe('user-ada')
  })

  it('opens the full purchases list from the detail page', async () => {
    renderDetail('/wallet/allowances/user-ada')
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    const purchases = section('purchases')
    expect(await purchases.findByText('$0.50')).toBeTruthy()
    fireEvent.click(purchases.getByRole('link', { name: 'View all purchases' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Agent Wallet' })).toBeTruthy()
    await waitFor(() => expect(document.getElementById('purchases')).toBeNull())
    expect(await screen.findByText('$0.50')).toBeTruthy()
  })

  it('opens the full mandates list from the detail page', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'GET /api/v1/wallet/finance/mandates': () =>
        json({ ...MANDATES, last_page: false, next_cursor: 'c2', total: 30 }),
    })
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    const mandates = await waitFor(() => section('mandates'))
    await mandates.findByRole('link', { name: 'Market research' })
    fireEvent.click(mandates.getByRole('link', { name: 'View all mandates' }))
    await waitFor(() => expect(document.getElementById('mandates')).toBeNull())
    expect(await screen.findByRole('link', { name: 'Market research' })).toBeTruthy()
  })

  it('offers the narrowest control with exposure after', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'PUT /api/v1/wallet/allowances/user-ada/freeze': () =>
        json({
          before: ALLOWANCE,
          after: {
            ...ALLOWANCE,
            frozen: true,
            frozen_reason: 'Lost laptop',
            frozen_by: ADA,
            frozen_at: '2026-10-04T10:00:00Z',
          },
          exposure_before: { ...EXPOSURE, scope: 'user', id: 'user-ada' },
          exposure: { ...EXPOSURE, scope: 'user', id: 'user-ada', signed_usd: '0.40' },
          after_is_current: true,
        }),
    })
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    await chooseHeaderItem('Ada Lovelace', 'Freeze allowance')
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('$1.50')).toBeTruthy()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Lost laptop' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Freeze allowance' }))
    const result = within(await screen.findByRole('dialog', { name: 'Allowance frozen' }))
    expect(result.getByText('Remaining Exposure after the action')).toBeTruthy()
    expect(result.getByText('$0.40')).toBeTruthy()
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada/freeze')).toEqual({
      frozen: true,
      reason: 'Lost laptop',
    })
    expect(requestsTo('PUT', '/api/v1/wallet/allowances/user-ada')).toHaveLength(0)
    const exposure = requestsTo('GET', '/api/v1/wallet/finance/exposure').find(
      (r) => new URL(r.url).searchParams.get('scope') === 'user',
    )
    expect(new URL(exposure!.url).searchParams.get('id')).toBe('user-ada')
  })

  it('a frozen allowance shows Frozen and offers no freeze', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'GET /api/v1/wallet/allowances': () =>
        json([{ ...ALLOWANCE, frozen: true, frozen_reason: 'Lost laptop', frozen_by: ADA }]),
    })
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Frozen')
    const menu = await openHeaderMenu('Ada Lovelace')
    expect(within(menu).queryByRole('menuitem', { name: 'Freeze allowance' })).toBeNull()
    expect(
      within(menu).getByRole('menuitem', { name: 'Unfreeze on Spending Allowances' }),
    ).toHaveAttribute('href', '/wallet/allowances')
  })

  it('hides the control from a reader', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER),
    })
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    expectNoHeaderMenu('Ada Lovelace')
  })

  it('renders a funding user without an allowance from their records', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'GET /api/v1/wallet/allowances': () => json([]),
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })).toBeTruthy()
    expect(section('allowance').getByText(/No Spending Allowance is set/)).toBeTruthy()
    expectNoHeaderMenu('Ada Lovelace')
    expect(document.querySelector('.page-header__badges')).toBeNull()
  })

  it('unknown id shows not found', async () => {
    renderDetail('/wallet/allowances/user-nobody', {
      'GET /api/v1/wallet/finance/mandates': () => json(EMPTY_MANDATES),
      'GET /api/v1/wallet/finance/purchases': () => json(EMPTY_PURCHASES),
      'GET /api/v1/wallet/finance/people/user-nobody': () =>
        json({ detail: { code: 'user_not_found' } }, 404),
    })
    expect(await screen.findByText(NOT_FOUND)).toBeTruthy()
  })

  it('a person without any wallet record still has a page with empty sections', async () => {
    renderDetail('/wallet/allowances/user-grace', {
      'GET /api/v1/wallet/allowances': () => json([]),
      'GET /api/v1/wallet/finance/mandates': () => json(EMPTY_MANDATES),
      'GET /api/v1/wallet/finance/purchases': () => json(EMPTY_PURCHASES),
      'GET /api/v1/wallet/finance/people/user-grace': () => json(GRACE),
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Grace Hopper' })).toBeTruthy()
    expect(document.querySelector('.page-header__eyebrow')?.textContent).toBe('Person')
    expect(section('allowance').getByText(/No Spending Allowance is set/)).toBeTruthy()
    expect(
      await section('mandates').findByText('This person has given no agent a Spending Mandate.'),
    ).toBeTruthy()
    expect(await section('purchases').findByText('No purchases yet.')).toBeTruthy()
    expect(screen.queryByText(NOT_FOUND)).toBeNull()
  })

  it('an invalid id shows not found without asking for records', async () => {
    renderDetail('/wallet/allowances/bad%20id')
    expect(await screen.findByText(NOT_FOUND)).toBeTruthy()
    expect(requestsTo('GET', '/api/v1/wallet/finance/purchases')).toHaveLength(0)
  })

  it('shows purchases as failed, never as empty, when they cannot load', async () => {
    renderDetail('/wallet/allowances/user-ada', {
      'GET /api/v1/wallet/finance/purchases': () => json({ detail: 'boom' }, 500),
    })
    await screen.findByRole('heading', { level: 1, name: 'Ada Lovelace' })
    expect(await section('purchases').findByText(/Failed to load purchases/)).toBeTruthy()
  })
})
