import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import {
  bodyOf,
  followLink,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../features/improvement/testing/harness'

stubFetch()

const decided = (id: string) =>
  json({
    proposal: { ...proposal({ id, status: 'applied' }), evidence: [], verification: null },
    item: null,
  })

const waiting = [
  proposal({ id: 'prop_1', title: 'Bench' }),
  proposal({ id: 'prop_2', title: 'Fiscal year', action: 'update' }),
]

describe('/admin/improvement', () => {
  it('lists waiting proposals, each linking to its page', async () => {
    const router = renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': (req) =>
          json({
            proposals: [
              proposal(),
              proposal({ id: 'prop_2', title: 'Fiscal year', status: 'applied' }),
            ].filter((row) =>
              new URL(req.url).searchParams.get('status') === 'open'
                ? row.status !== 'applied'
                : true,
            ),
          }),
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Bench' })
    expect(screen.queryByRole('link', { name: 'Fiscal year' })).not.toBeInTheDocument()
    expect(await followLink(router, 'Bench')).toBe('/admin/improvement/proposals/prop_1')
  })

  it('rejects one proposal from its row', async () => {
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': () => json({ proposals: [proposal()] }),
        'PATCH /api/memory/proposals/prop_1': () => decided('prop_1'),
      },
      { isAdmin: false },
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Reject Bench' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Reject this proposal?' }))
    await user.click(dialog.getByRole('button', { name: 'Reject' }))
    await waitFor(async () =>
      expect(await bodyOf('PATCH', '/api/memory/proposals/prop_1')).toEqual({
        decision: 'reject',
        note: null,
      }),
    )
  })

  it('approves the selected proposals after a confirmation that names what changes', async () => {
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': () => json({ proposals: waiting }),
        'PATCH /api/memory/proposals/prop_1': () => decided('prop_1'),
        'PATCH /api/memory/proposals/prop_2': () => decided('prop_2'),
      },
      { isAdmin: false },
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Select all shown' }))
    await user.click(
      within(screen.getByRole('group', { name: 'Actions for selected proposals' })).getByRole(
        'button',
        { name: 'Approve' },
      ),
    )
    const dialog = within(screen.getByRole('dialog', { name: 'Approve 2 proposals?' }))
    expect(dialog.getByText(/Adds 1 item and updates 1 in memory/)).toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: /Approve 2/ }))
    await waitFor(async () => {
      expect(await bodyOf('PATCH', '/api/memory/proposals/prop_1')).toEqual({ decision: 'approve' })
      expect(await bodyOf('PATCH', '/api/memory/proposals/prop_2')).toEqual({ decision: 'approve' })
    })
  })

  it('reports which proposals could not be decided and why, and keeps them selected', async () => {
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': () => json({ proposals: waiting }),
        'PATCH /api/memory/proposals/prop_1': () => decided('prop_1'),
        'PATCH /api/memory/proposals/prop_2': () =>
          json({ detail: { error: 'proposal_not_open' } }, 409),
      },
      { isAdmin: false },
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('checkbox', { name: 'Select all shown' }))
    await user.click(screen.getByRole('button', { name: 'Reject' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Reject 2 proposals?' }))
    await user.click(dialog.getByRole('button', { name: 'Reject 2' }))
    const report = await screen.findByRole('dialog', { name: '1 of 2 proposals rejected' })
    expect(within(report).getByText('Fiscal year')).toBeInTheDocument()
    expect(within(report).getByText(/already decided by someone else/)).toBeInTheDocument()
  })

  it('offers no decision on a proposal the viewer cannot decide', async () => {
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': () =>
          json({
            proposals: [
              proposal({ can_decide: false }),
              proposal({ id: 'prop_2', title: 'Fiscal year' }),
            ],
          }),
      },
      { isAdmin: false },
    )
    await screen.findByRole('button', { name: 'Approve Fiscal year' })
    expect(screen.queryByRole('button', { name: 'Approve Bench' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Select Bench' })).not.toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Select Fiscal year' })).toBeInTheDocument()
  })

  it('asks for confirmation before approving a proposal whose checks failed', async () => {
    const failedChecks = proposal({
      status: 'unverified',
      evaluation: {
        status: 'unverified',
        reason: 'no_lift',
        baseline_rate: 0.5,
        candidate_rate: 0.5,
        finished_at: null,
      },
    })
    renderAt(
      '/admin/improvement',
      { 'GET /api/memory/proposals': () => json({ proposals: [failedChecks] }) },
      { isAdmin: false },
    )
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Approve Bench' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Approve this proposal' }))
    expect(dialog.getByText(/The checks say it does not help/)).toBeInTheDocument()
    expect(dialog.getByRole('button', { name: 'Approve anyway' })).toBeInTheDocument()
  })

  it('shows the true total on the tab and loads the rest of a decided view page by page', async () => {
    const counts = { applied: 130, rejected: 2 }
    const applied = (from: number, to: number) =>
      Array.from({ length: to - from }, (_, i) =>
        proposal({ id: `prop_a${from + i}`, title: `Applied ${from + i}`, status: 'applied' }),
      )
    renderAt(
      '/admin/improvement?view=applied',
      {
        'GET /api/memory/proposals': (req) => {
          const offset = Number(new URL(req.url).searchParams.get('offset') ?? 0)
          return json({
            proposals: offset === 0 ? applied(0, 100) : applied(100, 130),
            status_counts: counts,
          })
        },
      },
      { isAdmin: false },
    )
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Applied 0' })
    expect(screen.getByRole('link', { name: /Applied\s*130/ })).toBeInTheDocument()
    await user.click(await screen.findByRole('button', { name: 'Load more' }))
    await screen.findByRole('link', { name: 'Applied 129' })
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument()
  })
})
