import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ACCESS, ACCESS_PATH, accessPage, accessView } from '../../features/wallet/access/fixtures'
import type { FinanceAccess } from '../../features/wallet/api/access'
import { OVERVIEW_READER } from '../../features/wallet/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requestsTo,
  rowWith,
  stubFetch,
  type Handler,
} from '../../features/wallet/testing/harness'

stubFetch()

const PAGE = '/wallet/access'
const EXPOSURE_PATH = '/api/v1/wallet/finance/exposure'

function mount(access: FinanceAccess, overrides: Record<string, Handler> = {}) {
  return renderAt(PAGE, {
    [`GET ${ACCESS_PATH}`]: () => json(accessPage([access])),
    ...overrides,
  })
}

async function row() {
  await screen.findByText('Research bot')
  return rowWith('Research bot')
}

function dialogNamed(name: RegExp | string) {
  return screen.getByRole('dialog', { name })
}

describe('Wallet purchased access', () => {
  it('lists purchased access with readable names, explained status and unknown balance', async () => {
    mount(ACCESS)
    const r = await row()
    expect(r.getByText('Apify')).toBeInTheDocument()
    expect(r.getByText('Ada Lovelace')).toBeInTheDocument()
    expect(r.getByRole('button', { name: 'Copy agent ID agent-research' })).toBeInTheDocument()
    expect(r.getByRole('button', { name: 'Copy user ID user-ada' })).toBeInTheDocument()
    expect(r.getByText(/Ready to call/)).toBeInTheDocument()
    expect(r.getByText('Unknown (not read from the merchant yet)')).toBeInTheDocument()
    expect(r.queryByText(/\$0(\.0+)?$/)).toBeNull()
    expect(r.getByText('2026-10-16 10:00:00 UTC')).toBeInTheDocument()
    expect(r.getByText('Groups: Sales, Operations')).toBeInTheDocument()
    expect(r.getByText('Locked')).toBeInTheDocument()
    expect(r.getByText('7 calls')).toBeInTheDocument()
    expect(r.getByText(/5 succeeded, 2 did not/)).toBeInTheDocument()
    expect(r.getByText(/Paid, but a newer one became active first/)).toBeInTheDocument()
  })

  it('keeps the row actions pinned while the table scrolls', async () => {
    mount(ACCESS)
    await row()
    expect(screen.getByRole('table')).toHaveClass('data-table--pinned-actions')
  })

  it('links each generation to its purchase permalink', async () => {
    mount(ACCESS)
    const r = await row()
    expect(r.getByRole('link', { name: /#2/ })).toHaveAttribute('href', '/wallet/purchases/p9')
    expect(r.getByRole('link', { name: /#1/ })).toHaveAttribute('href', '/wallet/purchases/p8')
  })

  it('shows a known balance with the time it was observed', async () => {
    mount({
      ...ACCESS,
      balance_status: 'ok',
      balance_usd: '0.000001',
      balance_observed_at: '2026-10-03T09:00:00Z',
    })
    const r = await row()
    expect(r.getByText('$0.000001')).toBeInTheDocument()
    expect(r.getByText('As of 2026-10-03 09:00:00 UTC')).toBeInTheDocument()
  })

  it('explains a failed access in plain language', async () => {
    mount({ ...ACCESS, status: 'failed', generations: [] })
    expect((await row()).getByText(/did not complete/)).toBeInTheDocument()
  })

  it('explains a revoked access with when and why and offers no actions', async () => {
    mount({
      ...ACCESS,
      status: 'revoked',
      revoked_by: 'admin-1',
      revoked_at: '2026-10-04T08:00:00Z',
      revoked_reason: 'Left the team',
    })
    const r = await row()
    expect(r.getByText('Reason: Left the team')).toBeInTheDocument()
    expect(r.getByText(/Revoked 2026-10-04 08:00:00 UTC/)).toBeInTheDocument()
    expect(r.queryByRole('button', { name: 'Revoke' })).toBeNull()
  })

  it('revoke asks for a reason and states what continues and what is at stake', async () => {
    mount(
      {
        ...ACCESS,
        balance_status: 'ok',
        balance_usd: '0.75',
        balance_observed_at: '2026-10-03T09:00:00Z',
      },
      {
        [`PUT ${ACCESS_PATH}/acc1/revocation`]: () =>
          json(accessView(ACCESS, { status: 'revoked' })),
      },
    )
    fireEvent.click((await row()).getByRole('button', { name: 'Revoke' }))
    const dialog = dialogNamed('Revoke purchased access')
    expect(
      within(within(dialog).getByRole('region', { name: 'What stops' })).getByText(
        'Every call to the Apify access through Agnes is refused, for Research bot and everyone it is shared with. No sharing change or renewal undoes it.',
      ),
    ).toBeInTheDocument()
    expect(
      within(within(dialog).getByRole('region', { name: 'What keeps running' })).getByText(
        'Other purchased access and new purchases keep working',
      ),
    ).toBeInTheDocument()
    const stake = within(within(dialog).getByRole('group', { name: 'What is at stake' }))
    expect(stake.getByText('$0.75')).toBeInTheDocument()
    expect(stake.getByText('As of 2026-10-03 09:00:00 UTC')).toBeInTheDocument()
    expect(
      stake.getByText(
        'Already paid; revoking stops all calls through Agnes, the credit is not refunded.',
      ),
    ).toBeInTheDocument()
    expect(within(dialog).queryByText(/Remaining Exposure/)).toBeNull()
    expect(requestsTo('GET', EXPOSURE_PATH)).toHaveLength(0)
    const confirm = within(dialog).getByRole('button', { name: 'Revoke access' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'left team' },
    })
    fireEvent.click(confirm)
    const result = await screen.findByRole('dialog', { name: 'Access revoked' })
    expect(within(result).getByText('Active')).toBeInTheDocument()
    expect(within(result).getByText('Revoked')).toBeInTheDocument()
    expect(within(result).queryByText(/Remaining Exposure/)).toBeNull()
    expect(
      within(within(result).getByRole('group', { name: 'What is at stake' })).getByText(
        'Unknown (no active credential at the merchant)',
      ),
    ).toBeInTheDocument()
    expect(await bodyOf('PUT', `${ACCESS_PATH}/acc1/revocation`)).toEqual({ reason: 'left team' })
  })

  it('an unread credit is unknown with the reason in the revoke dialog', async () => {
    mount(ACCESS)
    fireEvent.click((await row()).getByRole('button', { name: 'Revoke' }))
    const stake = within(
      within(dialogNamed('Revoke purchased access')).getByRole('group', {
        name: 'What is at stake',
      }),
    )
    expect(stake.getByText('Unknown (not read from the merchant yet)')).toBeInTheDocument()
  })

  it('shows a refused revocation readably and keeps the dialog open', async () => {
    mount(ACCESS, {
      [`PUT ${ACCESS_PATH}/acc1/revocation`]: () =>
        json({ error: 'access_not_found', message: 'access_not_found' }, 404),
    })
    fireEvent.click((await row()).getByRole('button', { name: 'Revoke' }))
    const dialog = dialogNamed('Revoke purchased access')
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'x' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Revoke access' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('(access_not_found)')
  })

  it('narrows only within the current sharing, locks it and shows the result', async () => {
    mount(ACCESS, {
      [`PUT ${ACCESS_PATH}/acc1/sharing`]: () =>
        json(
          accessView(ACCESS, {
            sharing: { everyone: false, group_ids: ['grp-sales'], locked: true },
          }),
        ),
    })
    fireEvent.click((await row()).getByRole('button', { name: 'Narrow' }))
    const dialog = dialogNamed(/Narrow who may call Apify access/)
    expect(within(dialog).queryByLabelText('Everyone')).toBeNull()
    fireEvent.click(within(dialog).getByLabelText('Operations'))
    const confirm = within(dialog).getByRole('button', { name: 'Narrow and lock' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'Too wide' },
    })
    fireEvent.click(confirm)
    const result = await screen.findByRole('dialog', { name: 'Sharing narrowed and locked' })
    expect(within(result).getByText('Groups: Sales')).toBeInTheDocument()
    expect(await bodyOf('PUT', `${ACCESS_PATH}/acc1/sharing`)).toEqual({
      sharing: ['group:grp-sales'],
      reason: 'Too wide',
    })
  })

  it('unlocks a locked access after a confirmation', async () => {
    let unlocked = false
    mount(ACCESS, {
      [`GET ${ACCESS_PATH}`]: () =>
        json(accessPage([{ ...ACCESS, sharing: { ...ACCESS.sharing, locked: !unlocked } }])),
      [`DELETE ${ACCESS_PATH}/acc1/sharing-lock`]: () => {
        unlocked = true
        return new Response(null, { status: 204 })
      },
    })
    fireEvent.click((await row()).getByRole('button', { name: 'Unlock' }))
    const dialog = within(dialogNamed(/Unlock sharing of Apify access/))
    expect(dialog.getByRole('button', { name: 'Unlock' })).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Reviewed' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Unlock' }))
    const result = await screen.findByRole('dialog', { name: 'Sharing unlocked' })
    const unlock = requestsTo('DELETE', `${ACCESS_PATH}/acc1/sharing-lock`)
    expect(new URL(unlock[0]!.url).searchParams.get('reason')).toBe('Reviewed')
    expect(within(result).getByText('Yes')).toBeInTheDocument()
    expect(within(result).getByText('No')).toBeInTheDocument()
  })

  it('offers reprovision only when the access is reprovisionable', async () => {
    mount(ACCESS)
    expect((await row()).queryByRole('button', { name: 'Reprovision' })).toBeNull()
  })

  it('reprovisions a paid failed access and shows the result', async () => {
    const failed = { ...ACCESS, status: 'provisioning_failed' as const, reprovisionable: true }
    mount(failed, {
      [`POST ${ACCESS_PATH}/acc1/provisioning`]: () =>
        json(accessView(failed, { status: 'active' })),
    })
    const r = await row()
    expect(r.getByText(/setup failed at the merchant/)).toBeInTheDocument()
    fireEvent.click(r.getByRole('button', { name: 'Reprovision' }))
    const dialog = within(dialogNamed(/Reprovision Apify access/))
    expect(dialog.getByRole('button', { name: 'Reprovision' })).toBeDisabled()
    fireEvent.change(dialog.getByLabelText('Reason (required)'), {
      target: { value: 'Merchant fixed' },
    })
    fireEvent.click(dialog.getByRole('button', { name: 'Reprovision' }))
    const result = await screen.findByRole('dialog', { name: 'Access reprovisioned' })
    expect(await bodyOf('POST', `${ACCESS_PATH}/acc1/provisioning`)).toEqual({
      reason: 'Merchant fixed',
    })
    expect(within(result).getByText('Setup failed')).toBeInTheDocument()
    expect(within(result).getByText('Active')).toBeInTheDocument()
  })

  it('reports a failed reprovision as failed, never as reprovisioned', async () => {
    mount(
      { ...ACCESS, status: 'provisioning_failed', reprovisionable: true },
      {
        [`POST ${ACCESS_PATH}/acc1/provisioning`]: () =>
          json(
            {
              error: 'reprovision_failed',
              detail: 'The retry did not activate the access (validation_failed).',
            },
            503,
          ),
      },
    )
    fireEvent.click((await row()).getByRole('button', { name: 'Reprovision' }))
    const dialog = dialogNamed(/Reprovision Apify access/)
    fireEvent.change(within(dialog).getByLabelText('Reason (required)'), {
      target: { value: 'Retry' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reprovision' }))
    expect(
      await screen.findByText(/Reprovision failed: Reprovisioning failed at the merchant/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('dialog', { name: 'Access reprovisioned' })).toBeNull()
  })

  it('loads more and shows each access once, keeping the newest row', async () => {
    mount(ACCESS, {
      [`GET ${ACCESS_PATH}`]: (r) =>
        new URL(r.url).searchParams.get('offset') === '100'
          ? json(
              accessPage([
                { ...ACCESS, buying_agent_name: 'Research bot v2' },
                { ...ACCESS, access_id: 'acc2', buying_agent_name: 'Older bot' },
              ]),
            )
          : json(accessPage([ACCESS], 100)),
    })
    await row()
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await screen.findByText('Older bot')
    expect(screen.queryByText('Research bot')).toBeNull()
    expect(screen.getAllByText('Research bot v2')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()
  })

  it('reader sees no actions', async () => {
    mount(
      { ...ACCESS, reprovisionable: true },
      { 'GET /api/v1/wallet/overview': () => json(OVERVIEW_READER) },
    )
    const r = await row()
    expect(await screen.findAllByText('Test funds')).not.toHaveLength(0)
    for (const name of ['Revoke', 'Narrow', 'Unlock', 'Reprovision'])
      expect(r.queryByRole('button', { name })).toBeNull()
    expect(screen.getByRole('table')).not.toHaveClass('data-table--pinned-actions')
  })
})
