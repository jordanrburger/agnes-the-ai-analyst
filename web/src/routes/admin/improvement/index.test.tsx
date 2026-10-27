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
    const dialog = within(screen.getByRole('dialog'))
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
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText(/adds 1 item/i)).toBeInTheDocument()
    expect(dialog.getByText(/updates 1/i)).toBeInTheDocument()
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
    const dialog = within(screen.getByRole('dialog'))
    await user.click(dialog.getByRole('button', { name: 'Reject 2' }))
    const report = await screen.findByRole('dialog')
    expect(within(report).getByText('Fiscal year')).toBeInTheDocument()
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

  it('shows one Status per row, what the viewer can decide first, when the switch is on', async () => {
    const rows = [
      proposal({ id: 'prop_1', title: 'Queued', created_at: '2026-10-12T09:00:00Z' }),
      proposal({
        id: 'prop_2',
        title: 'Not mine',
        created_at: '2026-10-11T09:00:00Z',
        can_decide: false,
        who_decides: { kind: 'admins', domain_ids: [] },
      }),
      proposal({
        id: 'prop_3',
        title: 'Passed',
        status: 'verified',
        evaluation: { status: 'verified', reason: null },
      }),
      proposal({
        id: 'prop_4',
        target_kind: 'semantic_model',
        action: 'update',
        created_at: '2026-10-09T09:00:00Z',
        semantic: {
          model_id: 'models/commercial',
          address: 'models/commercial#metric:net_revenue/description',
          op: 'replace_text',
          base_text: 'Revenue.',
          current_text: 'Revenue.',
          new_text: 'Revenue after refunds.',
          probe_verdict: 'not_runnable',
          probe_reason: null,
          supersedes_memory_item_ids: [],
        },
      }),
    ]
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': (req) =>
          json({
            proposals: rows.filter(
              (row) => row.target_kind === new URL(req.url).searchParams.get('target_kind'),
            ),
          }),
      },
      {
        isAdmin: false,
        memoryReview: { curator: true, metric_owner: true, review_status: true },
      },
    )
    await screen.findByRole('link', { name: 'Net revenue · description' })
    const titles = within(screen.getByRole('table'))
      .getAllByRole('link')
      .map((link) => link.textContent)
    expect(titles).toEqual(['Passed', 'Net revenue · description', 'Queued', 'Not mine'])
    expect(screen.queryByRole('columnheader', { name: 'Check' })).not.toBeInTheDocument()
    const notMine = screen.getByRole('link', { name: 'Not mine' }).closest('tr')
    expect(notMine).toHaveTextContent('Needs an admin')
    expect(screen.queryByRole('button', { name: 'Approve Not mine' })).not.toBeInTheDocument()
    expect(screen.getByText('No checks for semantic edits')).toBeInTheDocument()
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
    const dialog = within(screen.getByRole('dialog'))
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
          const params = new URL(req.url).searchParams
          if (params.get('target_kind') === 'semantic_model')
            return json({ detail: { error: 'not_a_curator' } }, 403)
          const first = !params.get('cursor')
          return json({
            proposals: first ? applied(0, 100) : applied(100, 130),
            next_cursor: first ? 'c1' : null,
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
  }, 20_000)

  it('lists the findings a metric owner may decide, who is not an admin or a curator', async () => {
    const finding = proposal({
      id: 'prop_f',
      title: 'Refunds',
      target_kind: 'semantic_model',
      domain_ids: [],
      semantic: {
        model_id: 'm',
        address: 'm#metric:revenue/description',
        op: 'replace_text',
        base_text: '',
        current_text: '',
        new_text: 'Refunds are excluded',
        probe_verdict: '',
        probe_reason: null,
        supersedes_memory_item_ids: [],
      },
    })
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': (req) =>
          json(
            new URL(req.url).searchParams.get('target_kind') === 'semantic_model'
              ? { proposals: [finding], status_counts: { unverified: 1 } }
              : { proposals: [], status_counts: {} },
          ),
      },
      { isAdmin: false, memoryReview: { curator: false, metric_owner: true } },
    )
    expect(
      await screen.findByRole('button', { name: 'Approve m#metric:revenue/description' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Conflicts' })).not.toBeInTheDocument()
  })

  it('does not ask a curator who owns no metric for semantic-layer findings', async () => {
    const asked: string[] = []
    renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': (req) => {
          asked.push(new URL(req.url).searchParams.get('target_kind') ?? '')
          return json({ proposals: [], status_counts: {} })
        },
      },
      { isAdmin: false, memoryReview: { curator: true, metric_owner: false } },
    )
    await screen.findByText('Nothing is waiting for review.')
    expect(new Set(asked)).toEqual(new Set(['memory']))
  })

  it('opens filtered to proposals whose checks could not run when the overview links here', async () => {
    const evaluation = (reason: string) => ({
      id: `ev_${reason}`,
      status: 'unverified',
      reason,
      baseline_rate: null,
      candidate_rate: null,
      finished_at: '2026-10-10T10:00:00Z',
    })
    renderAt(
      '/admin/improvement?f=%7B%22check%22%3A%5B%22Couldn%27t%20check%22%5D%7D',
      {
        'GET /api/memory/proposals': () =>
          json({
            proposals: [
              proposal({
                id: 'prop_error',
                title: 'Errored run',
                status: 'unverified',
                evaluation: evaluation('error'),
              }),
              proposal({
                id: 'prop_budget',
                title: 'Spent budget',
                status: 'unverified',
                evaluation: evaluation('budget_exhausted'),
              }),
              proposal({
                id: 'prop_nolift',
                title: 'No lift',
                status: 'unverified',
                evaluation: evaluation('no_lift'),
              }),
              proposal({
                id: 'prop_regression',
                title: 'Regression',
                status: 'unverified',
                evaluation: evaluation('regression'),
              }),
              proposal({ id: 'prop_unchecked', title: 'Unchecked' }),
            ],
          }),
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Errored run' })
    expect(screen.getByRole('link', { name: 'Spent budget' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'No lift' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Regression' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Unchecked' })).not.toBeInTheDocument()
  })

  it('searches the whole history on the server instead of the loaded rows', async () => {
    const asked: (string | null)[] = []
    renderAt(
      '/admin/improvement?q=churn',
      {
        'GET /api/memory/proposals': (req) => {
          asked.push(new URL(req.url).searchParams.get('q'))
          return json({ proposals: [proposal({ title: 'Churn rule' })], status_counts: {} })
        },
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Churn rule' })
    expect(asked.every((q) => q === 'churn')).toBe(true)
  })

  it('trims a search longer than the API accepts instead of failing the list', async () => {
    const lengths: number[] = []
    renderAt(
      `/admin/improvement?q=${'a'.repeat(250)}`,
      {
        'GET /api/memory/proposals': (req) => {
          lengths.push((new URL(req.url).searchParams.get('q') ?? '').length)
          return json({ proposals: [proposal({ title: 'Long' })], status_counts: {} })
        },
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Long' })
    expect(Math.max(...lengths)).toBe(200)
  })
})
