import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ADA, EXPOSURE, MERCHANT, OVERVIEW_READER } from '../../../features/wallet/testing/fixtures'
import { bodyOf, json, requestsTo, stubFetch } from '../../../features/wallet/testing/harness'
import type { Merchant } from '../../../features/wallet/api/merchants'
import {
  chooseHeaderItem,
  expectEntityHeader,
  expectNoHeaderMenu,
  openHeaderMenu,
  renderDetail,
  section,
} from '../../../features/wallet/detail/testing'

stubFetch()

const PAGE = '/wallet/merchants/mer1'
const PATCH = 'PATCH /api/v1/wallet/merchants/mer1'
const BLOCKED = {
  ...MERCHANT,
  status: 'blocked',
  status_reason: 'Overcharging',
  status_changed_by: ADA,
  status_changed_at: '2026-10-04T10:00:00Z',
}
const PROMOTED = { ...MERCHANT, status: 'promoted', daily_usd: '1.50', monthly_usd: '20.00' }

function result(after: Merchant) {
  return {
    before: MERCHANT,
    after,
    exposure_before: { ...EXPOSURE, scope: 'merchant', id: 'mer1' },
    exposure: { ...EXPOSURE, scope: 'merchant', id: 'mer1', signed_usd: '0.25' },
    after_is_current: true,
  }
}

describe('/wallet/merchants/$merchant_id', () => {
  it('renders from its id', async () => {
    renderDetail(PAGE)
    expect(await screen.findByRole('heading', { level: 1, name: 'Example API' })).toBeTruthy()
    expect(document.querySelector('.page-header__eyebrow')?.textContent).toBe('Merchant')
    expect(
      document.querySelector('.page-header__subtitle a[href="https://api.example.com"]'),
    ).not.toBeNull()
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Standard limits')
    expectEntityHeader(/Merchants your agents paid/)
    const limits = section('limits')
    expect(limits.queryByText('Standard limits')).toBeNull()
    expect(limits.getByText(/no limit of its own/)).toBeTruthy()
    const facts = section('facts')
    expect(facts.queryByText('https://api.example.com')).toBeNull()
    expect(facts.getByText('Research agent')).toBeTruthy()
    expect(facts.getByText('$2.00')).toBeTruthy()
  })

  it('shows custom limits with their ceilings', async () => {
    renderDetail(PAGE, { 'GET /api/v1/wallet/merchants': () => json([PROMOTED]) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    expect(section('limits').getByText('$1.50 a day · $20.00 a month')).toBeTruthy()
  })

  it('shows its purchases', async () => {
    renderDetail(PAGE)
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    const purchases = section('purchases')
    expect(await purchases.findByText('$0.50')).toBeTruthy()
    expect(purchases.getByRole('link', { name: 'View all purchases' }).getAttribute('href')).toBe(
      '/wallet/purchases?merchant=mer1',
    )
    const req = requestsTo('GET', '/api/v1/wallet/finance/purchases')[0]
    expect(new URL(req!.url).searchParams.get('merchant_id')).toBe('mer1')
  })

  it('offers the narrowest control with exposure after', async () => {
    renderDetail(PAGE, { [PATCH]: () => json(result(BLOCKED)) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    await chooseHeaderItem('Example API', 'Block merchant')
    const dialog = within(await screen.findByRole('dialog', { name: 'Block a Merchant' }))
    expect(await dialog.findByText('$1.50')).toBeTruthy()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Overcharging' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Block merchant' }))
    const shown = within(await screen.findByRole('dialog', { name: 'Merchant blocked' }))
    expect(shown.getByText('Remaining Exposure after the action')).toBeTruthy()
    expect(shown.getByText('$0.25')).toBeTruthy()
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'blocked',
      reason: 'Overcharging',
    })
    const exposure = requestsTo('GET', '/api/v1/wallet/finance/exposure').find(
      (r) => new URL(r.url).searchParams.get('scope') === 'merchant',
    )
    expect(new URL(exposure!.url).searchParams.get('id')).toBe('mer1')
  })

  it('sets merchant limits and shows the result', async () => {
    renderDetail(PAGE, { [PATCH]: () => json(result(PROMOTED)) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    fireEvent.click(await screen.findByRole('button', { name: 'Set merchant limits' }))
    fireEvent.change(await screen.findByLabelText(/Daily limit/), { target: { value: '1.50' } })
    fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: '20.00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save merchant limits' }))
    expect(await screen.findByRole('dialog', { name: 'Merchant limits set' })).toBeTruthy()
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'promoted',
      daily_usd: '1.50',
      monthly_usd: '20.00',
    })
  })

  it('a blocked merchant offers unblock', async () => {
    renderDetail(PAGE, { 'GET /api/v1/wallet/merchants': () => json([BLOCKED]) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    expect(document.querySelector('.page-header__badges')?.textContent).toBe('Blocked')
    expect(screen.queryByRole('button', { name: 'Set merchant limits' })).toBeNull()
    const menu = within(await openHeaderMenu('Example API'))
    expect(menu.getByRole('menuitem', { name: 'Unblock merchant' })).toBeTruthy()
    expect(menu.queryByRole('menuitem', { name: 'Block merchant' })).toBeNull()
    expect(section('limits').getByText('Overcharging')).toBeTruthy()
  })

  it('custom limits offer standard limits and block in the menu', async () => {
    renderDetail(PAGE, { 'GET /api/v1/wallet/merchants': () => json([PROMOTED]) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    expect(screen.getByRole('button', { name: 'Set merchant limits' })).toBeTruthy()
    const menu = within(await openHeaderMenu('Example API'))
    expect(menu.getByRole('menuitem', { name: 'Back to standard limits' })).toBeTruthy()
    expect(menu.getByRole('menuitem', { name: 'Block merchant' })).toBeTruthy()
  })

  it('hides the controls from a reader', async () => {
    renderDetail(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByRole('heading', { level: 1, name: 'Example API' })
    expectNoHeaderMenu('Example API')
    expect(screen.queryByRole('button', { name: 'Set merchant limits' })).toBeNull()
  })

  it('unknown id shows not found', async () => {
    renderDetail('/wallet/merchants/mer-nobody')
    expect(await screen.findByText('This merchant does not exist')).toBeTruthy()
  })
})
