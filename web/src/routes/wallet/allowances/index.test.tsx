import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  ADA,
  ALLOWANCE,
  DELETED_USER,
  EXPOSURE,
  GRACE,
  OVERVIEW_READER,
} from '../../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requestsTo,
  rowWith,
  stubFetch,
} from '../../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/allowances'
const FROZEN_LABEL = 'Frozen — stop this person’s agents from spending'

const GRACE_STATE = {
  user: GRACE,
  daily_usd: '1',
  monthly_usd: '5',
  frozen: false,
  frozen_reason: null,
  frozen_by: null,
  frozen_at: null,
  set_by: ADA,
  updated_at: '2026-10-04T00:00:00Z',
}

const FROZEN_STATE = {
  ...GRACE_STATE,
  user: ADA,
  daily_usd: '5.00',
  monthly_usd: '50.00',
  frozen: true,
  frozen_reason: 'Runaway agent',
  frozen_by: GRACE,
  frozen_at: '2026-10-04T08:00:00Z',
}

const USER_EXPOSURE = { ...EXPOSURE, scope: 'user', id: 'user-ada', signed_usd: '0.40' }

function ok(user: typeof ADA) {
  return () =>
    json({
      before: null,
      after: { ...GRACE_STATE, user },
      exposure_before: USER_EXPOSURE,
      exposure: USER_EXPOSURE,
    })
}

async function openSetAllowance() {
  await screen.findByText('Ada Lovelace')
  fireEvent.click(screen.getByRole('button', { name: 'Set allowance' }))
  return screen.findByRole('combobox', { name: /Person/ })
}

function fillLimits(daily: string, monthly: string) {
  fireEvent.change(screen.getByLabelText(/Daily limit/), { target: { value: daily } })
  fireEvent.change(screen.getByLabelText(/Monthly limit/), { target: { value: monthly } })
}

const TWO_ALLOWANCES = [
  { ...ALLOWANCE, set_by: null, used_today_usd: '0.5', pending_today_usd: '0' },
  { ...ALLOWANCE, set_by: null, user: GRACE, used_today_usd: '4', pending_today_usd: '0' },
]

function personIds() {
  return Array.from(document.querySelectorAll('tbody tr > td:first-child [data-person-id]')).map(
    (n) => n.getAttribute('data-person-id'),
  )
}

describe('Wallet allowances', () => {
  it('picks a person from the directory', async () => {
    renderAt(PAGE, { 'PUT /api/v1/wallet/allowances/user-grace': ok(GRACE) })
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'gr' } })
    const option = await screen.findByRole('option', { name: /Grace Hopper/ })
    expect(within(option).getByText('grace@example.com')).toBeInTheDocument()
    fireEvent.click(option)
    expect(screen.getByText('Selected: Grace Hopper (grace@example.com)')).toBeInTheDocument()
    fillLimits('1', '5')
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-grace')).toEqual({
      daily_usd: '1',
      monthly_usd: '5',
      frozen: false,
    })
    expect(new URL(requestsTo('GET', '/api/v1/wallet/people')[0]!.url).searchParams.get('q')).toBe(
      'gr',
    )
  })

  it('asks for two characters before searching', async () => {
    renderAt(PAGE)
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'g' } })
    expect(screen.getByText('Type at least 2 characters of a name or email.')).toBeInTheDocument()
    expect(requestsTo('GET', '/api/v1/wallet/people')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Save allowance' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('says when nobody matches', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/people': () => json([]) })
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'zz' } })
    expect(await screen.findByText('No active person matches “zz”.')).toBeInTheDocument()
  })

  it('a manager can assign their own allowance', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/people': () => json([ADA]),
      'PUT /api/v1/wallet/allowances/user-ada': ok(ADA),
    })
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'ada' } })
    fireEvent.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    fillLimits('2', '20')
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada')).toMatchObject({
      daily_usd: '2',
      monthly_usd: '20',
    })
  })

  it('picker works by keyboard', async () => {
    renderAt(PAGE, { 'PUT /api/v1/wallet/allowances/user-grace': ok(GRACE) })
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'ex' } })
    await screen.findByRole('option', { name: /Grace Hopper/ })
    expect(picker).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(picker, { key: 'ArrowDown' })
    const first = screen.getByRole('option', { name: /Ada Lovelace/ })
    expect(picker).toHaveAttribute('aria-activedescendant', first.id)
    expect(first).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(picker, { key: 'ArrowDown' })
    const second = screen.getByRole('option', { name: /Grace Hopper/ })
    expect(picker).toHaveAttribute('aria-activedescendant', second.id)
    fireEvent.keyDown(picker, { key: 'Enter' })
    expect(picker).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByText('Selected: Grace Hopper (grace@example.com)')).toBeInTheDocument()
    fillLimits('1', '5')
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    await screen.findByText('Allowance saved')
    expect(requestsTo('PUT', '/api/v1/wallet/allowances/user-grace')).toHaveLength(1)
  })

  it('escape closes the suggestions', async () => {
    renderAt(PAGE)
    const picker = await openSetAllowance()
    fireEvent.change(picker, { target: { value: 'ex' } })
    await screen.findByRole('option', { name: /Grace Hopper/ })
    fireEvent.keyDown(picker, { key: 'Escape' })
    expect(picker).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByRole('option')).not.toBeInTheDocument()
  })

  it('frozen checkbox has a visible label', async () => {
    renderAt(PAGE)
    await openSetAllowance()
    const box = screen.getByRole('checkbox', { name: FROZEN_LABEL })
    expect(box).toBeInTheDocument()
    expect(screen.getByText(FROZEN_LABEL).tagName).toBe('LABEL')
  })

  it('freezing asks for a reason and shows the server exposure before and after', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/finance/exposure': () => json(USER_EXPOSURE),
      'PUT /api/v1/wallet/allowances/user-ada/freeze': () =>
        json({
          before: { ...FROZEN_STATE, frozen: false, frozen_reason: null, frozen_by: null },
          after: FROZEN_STATE,
          exposure_before: { ...USER_EXPOSURE, signed_usd: '0.45' },
          exposure: { ...USER_EXPOSURE, signed_usd: '0.30' },
        }),
    })
    await screen.findByText('Ada Lovelace')
    fireEvent.click(rowWith('Ada Lovelace').getByRole('button', { name: 'Freeze' }))
    const dialog = await screen.findByRole('dialog', { name: 'Freeze a Spending Allowance' })
    expect(await within(dialog).findByText('$0.40')).toBeInTheDocument()
    const exposureCall = new URL(requestsTo('GET', '/api/v1/wallet/finance/exposure')[0]!.url)
    expect(exposureCall.searchParams.get('scope')).toBe('user')
    expect(exposureCall.searchParams.get('id')).toBe('user-ada')
    const confirm = within(dialog).getByRole('button', { name: 'Freeze allowance' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'Runaway agent' },
    })
    fireEvent.click(confirm)
    const result = await screen.findByRole('dialog', { name: 'Allowance frozen' })
    const before = within(
      within(result).getByRole('region', { name: 'Remaining Exposure before the action' }),
    )
    expect(before.getByText('$0.45')).toBeInTheDocument()
    expect(before.queryByText('$0.40')).not.toBeInTheDocument()
    expect(within(result).getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(within(result).getByText('$0.30')).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada/freeze')).toEqual({
      frozen: true,
      reason: 'Runaway agent',
    })
    expect(requestsTo('PUT', '/api/v1/wallet/allowances/user-ada')).toHaveLength(0)
  })

  it('an edit sends the version it started from and says when someone changed it since', async () => {
    renderAt(PAGE, {
      'PUT /api/v1/wallet/allowances/user-ada': () =>
        json({ detail: { code: 'allowance_changed' } }, 409),
    })
    await screen.findByText('Ada Lovelace')
    fireEvent.click(rowWith('Ada Lovelace').getByRole('button', { name: 'Edit' }))
    fillLimits('7', '70')
    fireEvent.click(await screen.findByRole('button', { name: 'Save allowance' }))
    expect(
      await screen.findByText(/changed this allowance since you opened it/),
    ).toBeInTheDocument()
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada')).toMatchObject({
      daily_usd: '7',
      monthly_usd: '70',
      expected_updated_at: ALLOWANCE.updated_at,
    })
  })

  it('ticking frozen in the form asks for a reason too', async () => {
    renderAt(PAGE, {
      'PUT /api/v1/wallet/allowances/user-ada': () =>
        json({
          before: ALLOWANCE,
          after: FROZEN_STATE,
          exposure_before: USER_EXPOSURE,
          exposure: USER_EXPOSURE,
        }),
    })
    await screen.findByText('Ada Lovelace')
    fireEvent.click(rowWith('Ada Lovelace').getByRole('button', { name: 'Edit' }))
    fireEvent.click(await screen.findByRole('checkbox', { name: FROZEN_LABEL }))
    fireEvent.click(screen.getByRole('button', { name: 'Save allowance' }))
    const dialog = await screen.findByRole('dialog', { name: 'Freeze a Spending Allowance' })
    expect(requestsTo('PUT', '/api/v1/wallet/allowances/user-ada')).toHaveLength(0)
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'Audit' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Freeze allowance' }))
    await screen.findByRole('dialog', { name: 'Allowance frozen' })
    expect(await bodyOf('PUT', '/api/v1/wallet/allowances/user-ada')).toMatchObject({
      frozen: true,
      frozen_reason: 'Audit',
      expected_updated_at: ALLOWANCE.updated_at,
    })
  })

  it('shows usage with pending against limits', async () => {
    renderAt(PAGE)
    await screen.findByText('Ada Lovelace')
    const row = rowWith('Ada Lovelace')
    expect(row.getByText('$0.50 used + $0.25 pending of $5.00')).toBeInTheDocument()
    expect(row.getByText('up to $4.25 left')).toBeInTheDocument()
    expect(row.getByText('$4.00 used + $0.25 pending of $50.00')).toBeInTheDocument()
    expect(row.getByText('up to $45.75 left')).toBeInTheDocument()
    expect(screen.getByText(/What is left is not guaranteed/)).toBeInTheDocument()
    expect(screen.getByText(/by purchase date, UTC/)).toBeInTheDocument()
  })

  it('shows usage over the limit as nothing left', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([{ ...ALLOWANCE, used_today_usd: '4.999999', pending_today_usd: '0.5' }]),
    })
    await screen.findByText('Ada Lovelace')
    expect(rowWith('Ada Lovelace').getByText('Nothing left today')).toBeInTheDocument()
  })

  it('meter marks eighty and hundred percent', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([
          {
            ...ALLOWANCE,
            set_by: null,
            daily_usd: '10',
            used_today_usd: '7.5',
            pending_today_usd: '0.5',
          },
          {
            ...ALLOWANCE,
            set_by: null,
            user: GRACE,
            daily_usd: '10',
            used_today_usd: '9',
            pending_today_usd: '1',
          },
        ]),
    })
    await screen.findByText('Ada Lovelace')
    const ada = rowWith('Ada Lovelace')
    const grace = rowWith('Grace Hopper')
    expect(ada.getByRole('meter', { name: 'Utilisation today' })).toHaveAttribute(
      'data-level',
      'eighty',
    )
    expect(ada.getByText('80% · 80% used or more')).toBeInTheDocument()
    expect(grace.getByRole('meter', { name: 'Utilisation today' })).toHaveAttribute(
      'data-level',
      'full',
    )
    expect(grace.getByText('100% · Fully used')).toBeInTheDocument()
    expect(ada.getByRole('meter', { name: 'Utilisation this month' })).toHaveAttribute(
      'data-level',
      'ok',
    )
  })

  it('meter colours each level differently from tokens', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([
          {
            ...ALLOWANCE,
            set_by: null,
            daily_usd: '10',
            used_today_usd: '1',
            pending_today_usd: '0',
          },
          {
            ...ALLOWANCE,
            set_by: null,
            user: GRACE,
            daily_usd: '10',
            used_today_usd: '8.5',
            pending_today_usd: '0',
          },
          {
            ...ALLOWANCE,
            set_by: null,
            user: { ...GRACE, id: 'u3', name: 'Alan Turing', email: 'alan@example.com' },
            daily_usd: '10',
            used_today_usd: '12',
            pending_today_usd: '0',
          },
        ]),
    })
    await screen.findByText('Ada Lovelace')
    const fill = (name: string) => {
      const meter = rowWith(name).getByRole('meter', { name: 'Utilisation today' })
      const style = (meter.firstElementChild as HTMLElement).style.background
      expect(style).toMatch(/^var\(--ds-[a-z-]+\)$/)
      expect((meter as HTMLElement).style.background).toBe('var(--ds-surface-sunken)')
      return style
    }
    const colours = new Set([fill('Ada Lovelace'), fill('Grace Hopper'), fill('Alan Turing')])
    expect(colours.size).toBe(3)
    expect(rowWith('Alan Turing').getByText('120% · Over the limit')).toBeInTheDocument()
  })

  it('a zero limit with spend is over the limit', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([
          {
            ...ALLOWANCE,
            set_by: null,
            daily_usd: '0',
            used_today_usd: '1',
            pending_today_usd: '0',
          },
        ]),
    })
    await screen.findByText('Ada Lovelace')
    const meter = rowWith('Ada Lovelace').getByRole('meter', { name: 'Utilisation today' })
    expect(meter).toHaveAttribute('data-level', 'over')
    expect(rowWith('Ada Lovelace').queryByText(/Utilisation unknown/)).toBeNull()
  })

  it('pending counts toward the meter', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([
          {
            ...ALLOWANCE,
            set_by: null,
            daily_usd: '10',
            used_today_usd: '0',
            pending_today_usd: '8',
          },
        ]),
    })
    await screen.findByText('Ada Lovelace')
    expect(
      rowWith('Ada Lovelace').getByRole('meter', { name: 'Utilisation today' }),
    ).toHaveAttribute('data-level', 'eighty')
  })

  it('lists the highest utilisation first by default and has no toggle for it', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/allowances': () => json(TWO_ALLOWANCES) })
    await screen.findByText('Ada Lovelace')
    expect(personIds()).toEqual(['user-grace', 'user-ada'])
    expect(screen.queryByRole('button', { name: 'Highest utilisation first' })).toBeNull()
  })

  it('sorts by clicking the column headers', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/allowances': () => json(TWO_ALLOWANCES) })
    await screen.findByText('Ada Lovelace')
    fireEvent.click(screen.getByRole('button', { name: 'Sort by person' }))
    expect(personIds()).toEqual(['user-ada', 'user-grace'])
    fireEvent.click(screen.getByRole('button', { name: 'Sort by person, descending' }))
    expect(personIds()).toEqual(['user-grace', 'user-ada'])
    fireEvent.click(screen.getByRole('button', { name: 'Sort by utilisation today' }))
    expect(personIds()).toEqual(['user-grace', 'user-ada'])
    fireEvent.click(screen.getByRole('button', { name: 'Sort by utilisation today, ascending' }))
    expect(personIds()).toEqual(['user-ada', 'user-grace'])
  })

  it('shows a person with one compact copy button and the email under the name', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/allowances': () => json(TWO_ALLOWANCES) })
    await screen.findByText('Ada Lovelace')
    const row = rowWith('Ada Lovelace')
    expect(row.getAllByRole('button', { name: 'Copy ID' })[0]).toHaveAttribute('title', 'Copy ID')
    expect(row.getAllByRole('button', { name: 'Copy ID' })[0]).toHaveTextContent('')
    expect(row.getByText('ada@example.com')).toBeInTheDocument()
  })

  it('rows link to the person page', async () => {
    renderAt(PAGE)
    await screen.findByText('Ada Lovelace')
    expect(rowWith('Ada Lovelace').getByRole('link', { name: 'Ada Lovelace' })).toHaveAttribute(
      'href',
      '/wallet/allowances/user-ada',
    )
  })

  it('set by shows a person', async () => {
    renderAt(PAGE)
    await screen.findByText('Ada Lovelace')
    const row = rowWith('Ada Lovelace')
    expect(row.getByText('Grace Hopper')).toBeInTheDocument()
    expect(row.queryByText('user-grace')).not.toBeInTheDocument()
    expect(row.getByText('2026-10-01 00:00:00 UTC')).toBeInTheDocument()
  })

  it('shows who froze a person, when and why', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () =>
        json([{ ...ALLOWANCE, ...FROZEN_STATE, set_by: GRACE }]),
    })
    await screen.findByText('Runaway agent')
    const row = rowWith('Runaway agent')
    expect(row.getByText('Frozen')).toBeInTheDocument()
    expect(row.getByText('2026-10-04 08:00:00 UTC')).toBeInTheDocument()
    expect(row.queryByRole('button', { name: 'Freeze' })).not.toBeInTheDocument()
  })

  it('shows a deleted user without exposing the id as their name', async () => {
    renderAt(PAGE, {
      'GET /api/v1/wallet/allowances': () => json([{ ...ALLOWANCE, user: DELETED_USER }]),
    })
    expect(await screen.findByText('Deleted user')).toBeInTheDocument()
    expect(screen.queryByText(/user-gone/)).not.toBeInTheDocument()
  })

  it('explains an empty list', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/allowances': () => json([]) })
    expect(
      await screen.findByText(/Nobody has a Spending Allowance yet\. Agents buy only/),
    ).toBeInTheDocument()
  })

  it('reader sees no edit actions', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByText('Ada Lovelace')
    expect(screen.queryByRole('button', { name: 'Set allowance' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Freeze' })).not.toBeInTheDocument()
  })
})
