import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  ADA,
  DELETED_USER,
  EXPOSURE,
  MANDATE,
  MANDATES,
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

const PAGE = '/wallet/mandates'
const LIST = '/api/v1/wallet/finance/mandates'

function listParams(): URLSearchParams[] {
  return requestsTo('GET', LIST).map((r) => new URL(r.url).searchParams)
}

async function waitForParams(check: (p: URLSearchParams) => boolean) {
  await waitFor(() => expect(listParams().some(check)).toBe(true))
}

const LIFETIME = {
  ...MANDATE,
  id: 'm2',
  task: 'Translate the docs',
  period: 'none',
  usage_window: { kind: 'lifetime' as const, start: null, end: null },
  settled_usd: '1.00',
  pending_usd: '0.000001',
  mandate_remaining_usd: null,
  status: 'revoked' as const,
  revoked_by: ADA,
  revoked_at: '2026-10-03T09:00:00Z',
  revoke_reason: 'Done',
}

const REVOCATION = {
  before: { id: 'm1', status: 'active', revoke_reason: null, revoked_at: null, revoked_by: null },
  after: {
    id: 'm1',
    status: 'revoked',
    revoke_reason: 'Runaway spending',
    revoked_at: '2026-10-04T10:02:00Z',
    revoked_by: ADA,
  },
  exposure_before: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.45' },
  exposure: { ...EXPOSURE, scope: 'mandate', id: 'm1', signed_usd: '0.40' },
}

async function openRowMenu(task: string) {
  const trigger = await screen.findByRole('button', { name: `Actions for mandate ${task}` })
  trigger.focus()
  fireEvent.keyDown(trigger, { key: 'Enter' })
  return screen.findByRole('menu')
}

function choose(menu: HTMLElement, name: string) {
  const item = within(menu).getByRole('menuitem', { name })
  item.focus()
  fireEvent.keyDown(item, { key: 'Enter' })
}

describe('Wallet mandates', () => {
  it('lists mandates with usage and window', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ ...MANDATES, mandates: [MANDATE, LIFETIME], total: 2 }),
    })
    await screen.findByText('Market research')
    const row = rowWith('Market research')
    expect(row.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(row.getByText('Research agent')).toBeInTheDocument()
    expect(row.getByText('Stated by the agent')).toBeInTheDocument()
    expect(row.getByText('$5.00')).toBeInTheDocument()
    expect(row.getByText('This month')).toBeInTheDocument()
    expect(row.getByText('2026-10-01 – 2026-10-31 UTC')).toBeInTheDocument()
    expect(row.getByText('$2.00')).toBeInTheDocument()
    expect(row.getByText('$0.25')).toBeInTheDocument()
    expect(row.getByText('$2.75')).toBeInTheDocument()
    expect(row.getByText('2026-10-31 00:00:00 UTC')).toBeInTheDocument()
    expect(row.getByText('Active')).toBeInTheDocument()
    const other = rowWith('Translate the docs')
    expect(other.getByText('Lifetime')).toBeInTheDocument()
    expect(other.getByText('$0.000001')).toBeInTheDocument()
    expect(other.getByText('None, the mandate is revoked')).toBeInTheDocument()
    expect(other.getByText('Revoked')).toBeInTheDocument()
    expect(other.getByText('Done')).toBeInTheDocument()
    expect(screen.getByText('2 mandates')).toBeInTheDocument()
    expect(screen.getByText('As of 2026-10-04 10:00:00 UTC')).toBeInTheDocument()
    const note = screen.getByRole('note', { name: 'Where mandates come from' })
    expect(within(note).getByRole('link', { name: 'Agents' })).toHaveAttribute('href', '/agents')
    expect(within(note).getByText('agnes wallet mandate create')).toBeInTheDocument()
  })

  it('states the payment window for newly signed payments', async () => {
    renderAt(PAGE, { [`GET ${LIST}`]: () => json(MANDATES) })
    await screen.findByText('Market research')
    const note = screen.getByRole('note', { name: 'Payment window' })
    expect(note).toHaveTextContent('Payment window for newly signed payments: up to 15 min.')
    expect(note).toHaveTextContent('until its window ends')
  })

  it('remaining is explained as not guaranteed', async () => {
    renderAt(PAGE)
    await screen.findByText('Market research')
    const toggle = rowWith('Market research').getByRole('button', { name: 'Also limited by…' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const panel = screen.getByRole('note', { name: 'Limits on Market research' })
    expect(within(panel).getByText(/not guaranteed spending power/)).toBeInTheDocument()
    expect(within(panel).getByText('Allowance left today')).toBeInTheDocument()
    expect(within(panel).getByText('$4.25')).toBeInTheDocument()
    expect(within(panel).getByText('$45.75')).toBeInTheDocument()
    expect(within(panel).getByText('$1.00')).toBeInTheDocument()
    expect(within(panel).getByText('$5')).toBeInTheDocument()
    expect(within(panel).getByText('Available in the wallet')).toBeInTheDocument()
    expect(within(panel).getByText('$120.25')).toBeInTheDocument()
    expect(within(panel).getByText(/Merchant limits/)).toBeInTheDocument()
  })

  it('shows unknown wallet availability and a frozen allowance', async () => {
    renderAt(PAGE, {
      [`GET ${LIST}`]: () =>
        json({
          ...MANDATES,
          mandates: [
            {
              ...MANDATE,
              effective_limits: {
                ...MANDATE.effective_limits,
                allowance_frozen: true,
                allowance_remaining_today_usd: null,
                allowance_remaining_month_usd: null,
                wallet_available_usd: null,
              },
            },
          ],
        }),
    })
    await screen.findByText('Market research')
    fireEvent.click(rowWith('Market research').getByRole('button', { name: 'Also limited by…' }))
    const panel = screen.getByRole('note', { name: 'Limits on Market research' })
    expect(within(panel).getByText(/Frozen/)).toBeInTheDocument()
    expect(within(panel).getByText(/Unknown/)).toBeInTheDocument()
  })

  it('revoke asks for a reason and shows the server exposure before and after', async () => {
    renderAt(PAGE, {
      [`PUT ${LIST}/m1/revocation`]: () => json(REVOCATION),
    })
    await screen.findByText('Market research')
    const reads = requestsTo('GET', LIST).length
    choose(await openRowMenu('Market research'), 'Revoke')
    const dialog = within(await screen.findByRole('dialog'))
    expect(await dialog.findByText('$1.50')).toBeInTheDocument()
    await waitFor(() =>
      expect(
        requestsTo('GET', '/api/v1/wallet/finance/exposure').some((r) => {
          const p = new URL(r.url).searchParams
          return p.get('scope') === 'mandate' && p.get('id') === 'm1'
        }),
      ).toBe(true),
    )
    const confirm = dialog.getByRole('button', { name: 'Revoke mandate' })
    expect(confirm).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Runaway spending' },
    })
    fireEvent.click(confirm)
    const result = within(await screen.findByRole('dialog', { name: 'Mandate revoked' }))
    const before = within(
      result.getByRole('region', { name: 'Remaining Exposure before the action' }),
    )
    expect(before.getByText('$0.45')).toBeInTheDocument()
    expect(before.queryByText('$1.50')).not.toBeInTheDocument()
    expect(result.getByText('Remaining Exposure after the action')).toBeInTheDocument()
    expect(result.getAllByText('$0.40').length).toBeGreaterThan(0)
    expect(result.getByText('Runaway spending')).toBeInTheDocument()
    expect(await bodyOf('PUT', `${LIST}/m1/revocation`)).toEqual({ reason: 'Runaway spending' })
    await waitFor(() => expect(requestsTo('GET', LIST).length).toBeGreaterThan(reads))
  })

  it('shows a refused revocation in the dialog', async () => {
    renderAt(PAGE, {
      [`PUT ${LIST}/m1/revocation`]: () =>
        json({ detail: { code: 'mandate_not_active', message: 'The mandate expired.' } }, 409),
    })
    await screen.findByText('Market research')
    choose(await openRowMenu('Market research'), 'Revoke')
    const dialog = within(await screen.findByRole('dialog'))
    fireEvent.change(dialog.getByLabelText('Reason (required)'), { target: { value: 'x' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Revoke mandate' }))
    expect(await dialog.findByRole('alert')).toBeInTheDocument()
  })

  it('filters live in the URL', async () => {
    renderAt(`${PAGE}?status=active&user=user-ada&agent=agent-research&junk=1`)
    await screen.findByText('Market research')
    await waitForParams(
      (p) =>
        p.get('status') === 'active' &&
        p.get('user_id') === 'user-ada' &&
        p.get('agent_id') === 'agent-research',
    )
    expect(screen.getByRole('button', { name: 'Remove filter Person: Ada Lovelace' })).toBeVisible()
    expect(
      screen.getByRole('button', { name: 'Remove filter Agent: Research agent' }),
    ).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitForParams((p) => !p.has('status') && !p.has('user_id') && !p.has('agent_id'))
    fireEvent.change(screen.getByLabelText('Person'), { target: { value: 'user-go' } })
    const deleted = await screen.findByRole('button', { name: 'Deleted user' })
    expect(deleted).toHaveAttribute('title', DELETED_USER.id)
    fireEvent.click(deleted)
    await waitForParams((p) => p.get('user_id') === DELETED_USER.id)
    expect(screen.getByRole('button', { name: 'Remove filter Person: Deleted user' })).toBeVisible()
  })

  it('drops invalid filter values', async () => {
    renderAt(`${PAGE}?status=deleted&user=${encodeURIComponent('a b')}`)
    await screen.findByText('Market research')
    const params = listParams()
    expect(params.every((p) => !p.has('status') && !p.has('user_id'))).toBe(true)
  })

  it('a mandate filter shows that mandate', async () => {
    renderAt(`${PAGE}?mandate=m2`, {
      [`GET ${LIST}`]: () => json({ ...MANDATES, mandates: [LIFETIME], total: 1 }),
    })
    await screen.findByText('Translate the docs')
    expect(listParams().every((p) => p.get('mandate_id') === 'm2')).toBe(true)
    expect(
      screen.getByRole('button', { name: 'Remove filter Mandate: Translate the docs' }),
    ).toBeVisible()
  })

  it('filters by status and agent from the page', async () => {
    renderAt(PAGE)
    await screen.findByText('Market research')
    fireEvent.click(screen.getByRole('radio', { name: 'Expired' }))
    await waitForParams((p) => p.get('status') === 'expired')
    await screen.findByText('Market research')
    choose(await openRowMenu('Market research'), 'Show only this agent’s mandates')
    await waitForParams((p) => p.get('agent_id') === 'agent-research')
  })

  it('reader cannot revoke', async () => {
    renderAt(PAGE, { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) })
    await screen.findByText('Market research')
    const menu = await openRowMenu('Market research')
    expect(within(menu).queryByRole('menuitem', { name: 'Revoke' })).toBeNull()
    expect(within(menu).getByRole('menuitem', { name: 'Copy mandate ID' })).toBeVisible()
  })

  it('the row menu filters by person and has no inline Show only links', async () => {
    renderAt(PAGE)
    await screen.findByText('Market research')
    expect(screen.queryByText('Show only')).toBeNull()
    const menu = await openRowMenu('Market research')
    expect(within(menu).getByRole('menuitem', { name: 'Revoke' })).toBeVisible()
    choose(menu, 'Show only this person’s mandates')
    await waitForParams((p) => p.get('user_id') === 'user-ada')
  })

  it('filters by a deleted person and agent from the row menu', async () => {
    const gone = {
      ...MANDATE,
      funding_user: { ...MANDATE.funding_user, deleted: true },
      agent: { ...MANDATE.agent, deleted: true },
    }
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ ...MANDATES, mandates: [gone], total: 1 }),
    })
    choose(await openRowMenu(MANDATE.task), 'Show only this person’s mandates')
    await waitForParams((p) => p.get('user_id') === MANDATE.funding_user.id)
    choose(await openRowMenu(MANDATE.task), 'Show only this agent’s mandates')
    await waitForParams((p) => p.get('agent_id') === MANDATE.agent.id)
  })

  it('reports whether the mandate ID was copied', async () => {
    const writeText = vi
      .fn()
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error('denied'))
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    renderAt(PAGE)
    await screen.findByText('Market research')
    choose(await openRowMenu('Market research'), 'Copy mandate ID')
    expect(await screen.findByText('Mandate ID copied')).toBeInTheDocument()
    choose(await openRowMenu('Market research'), 'Copy mandate ID')
    expect(await screen.findByText('Could not copy the mandate ID')).toBeInTheDocument()
  })

  it('clamps a long task to two lines and keeps the full text in the title', async () => {
    const task = 'Research the market for ' + 'very long task text '.repeat(20)
    renderAt(PAGE, {
      [`GET ${LIST}`]: () => json({ ...MANDATES, mandates: [{ ...MANDATE, task }], total: 1 }),
    })
    const link = await screen.findByRole('link', { name: task.trim() })
    expect(link).toHaveAttribute('title', task)
    expect(screen.getByText('Stated by the agent')).toHaveClass('tw:text-muted-foreground')
  })
})
