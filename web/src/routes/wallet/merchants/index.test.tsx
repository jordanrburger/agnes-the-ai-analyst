import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ADA, EXPOSURE, MERCHANT, OVERVIEW_READER } from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requests,
  requestsTo,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/merchants'
const LIST = 'GET /api/v1/wallet/merchants'
const PATCH = 'PATCH /api/v1/wallet/merchants/mer1'

const PROMOTED = {
  ...MERCHANT,
  id: 'mer2',
  origin: 'https://data.example.org',
  display_name: 'Data Vendor',
  status: 'promoted',
  daily_usd: '1.50',
  monthly_usd: '20.00',
  purchase_count: 9,
  settled_count: 8,
}

const BLOCKED = {
  ...MERCHANT,
  id: 'mer3',
  origin: 'https://spam.example.net',
  display_name: 'Spam Shop',
  status: 'blocked',
  status_reason: 'overcharging',
  status_changed_by: ADA,
  status_changed_at: '2026-10-02T10:00:00Z',
  purchase_count: 1,
  settled_count: 0,
}

const ALL = [MERCHANT, PROMOTED, BLOCKED]

function result(after: typeof MERCHANT | typeof BLOCKED | typeof PROMOTED) {
  return {
    before: MERCHANT,
    after,
    exposure_before: { ...EXPOSURE, scope: 'merchant', id: 'mer1' },
    exposure: { ...EXPOSURE, scope: 'merchant', id: 'mer1', signed_usd: '0.25' },
    after_is_current: true,
  }
}

async function openMenu(name: string) {
  const trigger = await screen.findByRole('button', { name: `Actions for ${name}` })
  trigger.focus()
  fireEvent.keyDown(trigger, { key: 'Enter' })
  return screen.findByRole('menu')
}

function choose(menu: HTMLElement, name: string) {
  const item = within(menu).getByRole('menuitem', { name })
  item.focus()
  fireEvent.keyDown(item, { key: 'Enter' })
}

describe('Wallet merchants', () => {
  it('the row menu is an icon-only trigger and the name links to the detail page', async () => {
    renderAt(PAGE)
    await screen.findByText('Example API')
    const trigger = screen.getByRole('button', { name: 'Actions for Example API' })
    expect(trigger).toHaveTextContent('')
    const row = rowWith('Example API')
    expect(row.getByRole('link', { name: 'Example API' })).toHaveAttribute(
      'href',
      '/wallet/merchants/mer1',
    )
    expect(row.getByRole('link', { name: 'Example API' })).toHaveClass('tw:font-semibold')
    expect(row.getByText('https://api.example.com')).toHaveClass('tw:text-muted-foreground')
    expect(row.queryByRole('link', { name: 'https://api.example.com' })).toBeNull()
  })

  it('shows the origin once when the name is the origin', async () => {
    renderAt(PAGE, {
      [LIST]: () => json([{ ...MERCHANT, display_name: null, origin: 'https://api.example.com' }]),
    })
    await screen.findAllByText('https://api.example.com')
    expect(rowWith('https://api.example.com').getAllByText('https://api.example.com')).toHaveLength(
      1,
    )
  })

  it('uses limits language not promote', async () => {
    renderAt(PAGE, { [LIST]: () => json(ALL) })
    await screen.findByText('Example API')
    expect(rowWith('Example API').getByText('Standard limits')).toBeInTheDocument()
    expect(rowWith('Data Vendor').getByText('Custom limits')).toBeInTheDocument()
    expect(rowWith('Data Vendor').getByText('$1.50 a day · $20.00 a month')).toBeInTheDocument()
    expect(rowWith('Spam Shop').getByText('Blocked')).toBeInTheDocument()
    expect(rowWith('Spam Shop').getByText('overcharging')).toBeInTheDocument()
    const legend = screen.getByRole('region', { name: 'What the merchant limits mean' })
    expect(within(legend).getByText(/no limit of its own/)).toBeInTheDocument()
    expect(within(legend).getByText(/its own daily and monthly ceiling/)).toBeInTheDocument()
    expect(within(legend).getByText(/refuses every new purchase/)).toBeInTheDocument()
    expect(screen.queryByText(/promot/i)).toBeNull()
    expect(screen.queryByText(/observed/i)).toBeNull()
    const menu = await openMenu('Example API')
    expect(within(menu).getByRole('menuitem', { name: 'Set merchant limits' })).toBeVisible()
  })

  it('keeps the row actions pinned while the table scrolls', async () => {
    renderAt(PAGE)
    await screen.findByText('Example API')
    expect(screen.getByRole('table')).toHaveClass('data-table--pinned-actions')
  })

  it('shows purchase count', async () => {
    renderAt(PAGE)
    await screen.findByText('Example API')
    const row = rowWith('Example API')
    expect(row.getByText('4')).toBeInTheDocument()
    expect(row.getByText('3 settled')).toBeInTheDocument()
    expect(row.getByText('$0.50')).toBeInTheDocument()
    expect(row.getByText('$2.00')).toBeInTheDocument()
    expect(row.getByText('Research agent')).toBeInTheDocument()
  })

  it('origin is a safe external link', async () => {
    renderAt(PAGE, {
      [LIST]: () =>
        json([MERCHANT, { ...PROMOTED, origin: 'javascript:alert(1)', display_name: 'Odd' }]),
    })
    const link = await screen.findByRole('link', { name: /https:\/\/api\.example\.com/ })
    expect(link).toHaveAttribute('href', 'https://api.example.com')
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(rowWith('Odd').queryByRole('link', { name: /javascript/ })).toBeNull()
    expect(rowWith('Odd').getByRole('link', { name: 'Odd' })).toHaveAttribute(
      'href',
      '/wallet/merchants/mer2',
    )
    expect(rowWith('Odd').getByText('javascript:alert(1)')).toBeInTheDocument()
  })

  it('block asks for a reason and shows exposure after', async () => {
    renderAt(PAGE, { [PATCH]: () => json(result(BLOCKED)) })
    await screen.findByText('Example API')
    choose(await openMenu('Example API'), 'Block')
    const dialog = await screen.findByRole('dialog', { name: 'Block a Merchant' })
    await within(dialog).findByText('$1.50')
    const exposure = requestsTo('GET', '/api/v1/wallet/finance/exposure').map(
      (r) => new URL(r.url).searchParams,
    )
    expect(exposure.some((p) => p.get('scope') === 'merchant' && p.get('id') === 'mer1')).toBe(true)
    const confirm = within(dialog).getByRole('button', { name: 'Block merchant' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'overcharging' },
    })
    fireEvent.click(confirm)
    const shown = await screen.findByRole('dialog', { name: 'Merchant blocked' })
    expect(within(shown).getByText('Remaining Exposure before the action')).toBeInTheDocument()
    expect(within(shown).getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(within(shown).getAllByText('$0.25').length).toBeGreaterThan(0)
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'blocked',
      reason: 'overcharging',
    })
  })

  it('row menu opens and works by keyboard', async () => {
    renderAt(PAGE)
    await screen.findByText('Example API')
    const menu = await openMenu('Example API')
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((i) => i.textContent),
    ).toEqual(['Set merchant limits', 'Block', 'View purchases'])
    choose(menu, 'View purchases')
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/v1/wallet/finance/purchases').some(
          (r) => new URL(r.url).searchParams.get('merchant_id') === 'mer1',
        ),
      ).toBe(true),
    )
  })

  it('search lives in the URL', async () => {
    renderAt(`${PAGE}?q=data.example`, { [LIST]: () => json(ALL) })
    await screen.findByText('Data Vendor')
    expect(screen.getByRole('searchbox', { name: 'Search merchants' })).toHaveValue('data.example')
    expect(screen.queryByText('Example API')).toBeNull()
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search merchants' }), {
      target: { value: 'spam' },
    })
    await screen.findByText('Spam Shop')
    expect(screen.queryByText('Data Vendor')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await screen.findByText('Example API')
    expect(screen.getByText('Data Vendor')).toBeInTheDocument()
  })

  it('status filter lives in the URL and drops unknown values', async () => {
    renderAt(`${PAGE}?status=blocked&status=bogus&extra=1`, { [LIST]: () => json(ALL) })
    await screen.findByText('Spam Shop')
    expect(screen.queryByText('Example API')).toBeNull()
    expect(screen.getByRole('button', { name: 'Blocked' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Custom limits' }))
    await screen.findByText('Data Vendor')
    expect(screen.queryByText('Spam Shop')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    await screen.findByText('Example API')
  })

  it('sets merchant limits with an optional reason and shows the result', async () => {
    renderAt(PAGE, { [PATCH]: () => json(result({ ...MERCHANT, ...PROMOTED, id: 'mer1' })) })
    await screen.findByText('Example API')
    choose(await openMenu('Example API'), 'Set merchant limits')
    fireEvent.change(await screen.findByLabelText(/Daily limit/), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: '30' } })
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'trusted vendor' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save merchant limits' }))
    await screen.findByRole('dialog', { name: 'Merchant limits set' })
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'promoted',
      daily_usd: '2',
      monthly_usd: '30',
      reason: 'trusted vendor',
    })
  })

  it('shows a limits refusal readably', async () => {
    renderAt(PAGE, {
      [PATCH]: () =>
        json(
          { detail: { code: 'invalid_amount', message: 'daily_usd is not a decimal number' } },
          422,
        ),
    })
    await screen.findByText('Example API')
    choose(await openMenu('Example API'), 'Set merchant limits')
    fireEvent.change(await screen.findByLabelText(/Daily limit/), { target: { value: 'x' } })
    fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: '10' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save merchant limits' }))
    expect(
      await screen.findByText(
        'The amount is not valid: daily_usd is not a decimal number (invalid_amount)',
      ),
    ).toBeInTheDocument()
  })

  it('unblocks only after a confirmation with exposure and shows the result', async () => {
    renderAt(PAGE, {
      [LIST]: () => json([{ ...BLOCKED, id: 'mer1' }]),
      [PATCH]: () => json({ ...result(MERCHANT), before: { ...BLOCKED, id: 'mer1' } }),
    })
    await screen.findByText('Spam Shop')
    const menu = await openMenu('Spam Shop')
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((i) => i.textContent),
    ).toEqual(['Unblock', 'View purchases'])
    choose(menu, 'Unblock')
    const dialog = await screen.findByRole('dialog', { name: 'Unblock Spam Shop' })
    await within(dialog).findByText('$1.50')
    expect(requests.some((r) => r.method === 'PATCH')).toBe(false)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unblock' }))
    await screen.findByRole('dialog', { name: 'Merchant unblocked' })
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({ status: 'observed' })
  })

  it('returns a merchant to standard limits with its reason', async () => {
    renderAt(PAGE, {
      [LIST]: () => json([{ ...PROMOTED, id: 'mer1' }]),
      [PATCH]: () => json(result(MERCHANT)),
    })
    await screen.findByText('Data Vendor')
    choose(await openMenu('Data Vendor'), 'Back to standard limits')
    const dialog = await screen.findByRole('dialog', {
      name: 'Back to standard limits: Data Vendor',
    })
    fireEvent.change(within(dialog).getByLabelText('Reason (optional)'), {
      target: { value: 'contract ended' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to standard limits' }))
    await screen.findByRole('dialog', { name: 'Merchant back to standard limits' })
    expect(await bodyOf('PATCH', '/api/v1/wallet/merchants/mer1')).toEqual({
      status: 'observed',
      reason: 'contract ended',
    })
  })

  it('a reader only views purchases', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByText('Example API')
    await waitFor(() => expect(requestsTo('GET', '/api/v1/wallet/overview').length).toBe(1))
    const menu = await openMenu('Example API')
    await waitFor(() =>
      expect(
        within(menu)
          .getAllByRole('menuitem')
          .map((i) => i.textContent),
      ).toEqual(['View purchases']),
    )
  })
})
