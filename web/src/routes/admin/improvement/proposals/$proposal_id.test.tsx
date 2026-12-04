import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import {
  bodyOf,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../../features/improvement/testing/harness'

stubFetch()

const PATH = '/api/memory/proposals/prop_1'

const passedChecks = {
  status: 'verified',
  reason: null,
  baseline_rate: 0.2,
  candidate_rate: 0.9,
  finished_at: null,
}

const inHeader = async () => {
  const title = await screen.findByRole('heading', { level: 1 })
  const header = title.closest<HTMLElement>('.page-header')
  if (!header) throw new Error('no page header')
  return within(header)
}

describe('/admin/improvement/proposals/$proposal_id', () => {
  it('approves with only an optional note, sending the statement as proposed', async () => {
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () =>
        json({ ...proposal({ evaluation: passedChecks }), evidence: [], verification: null }),
      'GET /api/memory/checks': () => json({ checks: [] }),
      [`PATCH ${PATH}`]: () =>
        json({
          proposal: { ...proposal({ status: 'applied' }), evidence: [], verification: null },
          item: null,
        }),
    })
    const user = userEvent.setup()
    await user.click((await inHeader()).getByRole('button', { name: 'Approve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Approve this proposal' }))
    expect(dialog.queryByLabelText('Statement')).not.toBeInTheDocument()
    expect(dialog.queryByLabelText('Title')).not.toBeInTheDocument()
    expect(dialog.queryByLabelText('Reaches')).not.toBeInTheDocument()
    await user.click(dialog.getByRole('button', { name: 'Approve and apply' }))
    await waitFor(async () =>
      expect(await bodyOf('PATCH', PATH)).toMatchObject({
        decision: 'approve',
        statement: proposal().statement,
        domain_ids: ['md_finance'],
      }),
    )
  })

  it('keeps the Approve dialog and its note when someone saved a new wording meanwhile', async () => {
    const saved = 'Bench means the is_bench flag and a start date in the past.'
    let refused = false
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () =>
        json({
          ...proposal({ evaluation: passedChecks, ...(refused ? { statement: saved } : {}) }),
          evidence: [],
          verification: null,
        }),
      'GET /api/memory/checks': () => json({ checks: [] }),
      [`PATCH ${PATH}`]: () => {
        refused = true
        return json({ detail: { error: 'statement_changed' } }, 409)
      },
    })
    const user = userEvent.setup()
    await user.click((await inHeader()).getByRole('button', { name: 'Approve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Approve this proposal' }))
    await user.type(dialog.getByLabelText('Note (optional)'), 'checked')
    await user.click(dialog.getByRole('button', { name: 'Approve and apply' }))
    expect(await bodyOf('PATCH', PATH)).toMatchObject({
      expected_statement: proposal().statement,
    })
    await dialog.findByText('This statement was changed while you had it open')
    expect(dialog.getByRole('button', { name: 'Approve and apply' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    expect(dialog.getByLabelText('Note (optional)')).toHaveValue('checked')
    await user.click(dialog.getByRole('button', { name: 'Use the latest' }))
    expect(dialog.getByRole('button', { name: 'Approve and apply' })).toBeEnabled()
  })

  const failedChecks = { ...passedChecks, status: 'unverified', reason: 'no_lift' }
  const erroredChecks = { ...passedChecks, status: 'unverified', reason: 'error' }
  const detail = (overrides: Record<string, unknown>) => ({
    ...proposal(overrides),
    evidence: [],
    verification: null,
  })
  const open = (overrides: Record<string, unknown>, extra: Record<string, () => Response> = {}) =>
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () => json(detail(overrides)),
      'GET /api/memory/checks': () => json({ checks: [] }),
      ...extra,
    })

  it('shows Approve and Reject beside each other, not behind the menu', async () => {
    open({ evaluation: passedChecks })
    const header = await inHeader()
    expect(header.getByRole('button', { name: 'Approve' })).toBeVisible()
    expect(header.getByRole('button', { name: 'Reject' })).toBeVisible()
    await userEvent.setup().click(header.getByRole('button', { name: /More actions/ }))
    expect(screen.queryByRole('menuitem', { name: 'Reject' })).not.toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Re-run checks' })).toBeInTheDocument()
  })

  it('keeps the failed-checks advice without repeating the Reject in the header', async () => {
    open(
      { status: 'unverified', evaluation: failedChecks },
      {
        [`PATCH ${PATH}`]: () => json({ proposal: detail({ status: 'rejected' }), item: null }),
      },
    )
    const user = userEvent.setup()
    const heading = await screen.findByText('Next step: Reject, or edit and re-check')
    const noteBox = heading.closest<HTMLElement>('.note')
    if (!noteBox) throw new Error('no note')
    const note = within(noteBox)
    expect(note.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(note.getByRole('button', { name: 'Edit statement' })).toBeInTheDocument()
    await user.click((await inHeader()).getByRole('button', { name: 'Reject' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Reject this proposal?' }))
    await user.click(dialog.getByRole('button', { name: 'Reject' }))
    await waitFor(async () =>
      expect(await bodyOf('PATCH', PATH)).toMatchObject({ decision: 'reject' }),
    )
  })

  it('re-runs the checks from the note and keeps it out of the menu', async () => {
    open(
      { status: 'unverified', evaluation: erroredChecks },
      {
        [`POST ${PATH}/evaluations`]: () => json({ proposal_id: 'prop_1', status: 'drafted' }, 202),
      },
    )
    const user = userEvent.setup()
    await screen.findByText('Next step: Run the checks again')
    await user.click((await inHeader()).getByRole('button', { name: /More actions/ }))
    expect(screen.queryByRole('menuitem', { name: 'Re-run checks' })).not.toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Re-run checks' }))
    await waitFor(() => expect(bodyOf('POST', `${PATH}/evaluations`)).resolves.toBeNull())
  })

  it('offers Edit statement for an instruction-like statement and warns when approving', async () => {
    open({
      status: 'verified',
      evaluation: passedChecks,
      directive_findings: [{ pattern: 'always', excerpt: 'Always answer' }],
    })
    const user = userEvent.setup()
    expect(await screen.findByRole('button', { name: 'Edit statement' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit and approve' })).not.toBeInTheDocument()
    await user.click((await inHeader()).getByRole('button', { name: 'Approve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Approve this proposal' }))
    expect(dialog.getByRole('button', { name: 'Approve anyway' })).toBeInTheDocument()
  })

  it('shows no decide controls to a viewer who cannot decide', async () => {
    open({
      evaluation: failedChecks,
      status: 'unverified',
      can_decide: false,
      who_decides: { kind: 'domain_curators', domain_ids: ['md_finance'] },
    })
    await screen.findByText(/^Next step: Needs/)
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
  })

  it('shows no actions once decided', async () => {
    open({ status: 'applied', decided_at: '2026-10-11T09:00:00Z' })
    await screen.findByText('Applied')
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reject' })).not.toBeInTheDocument()
    expect(screen.queryByText(/Next step/)).not.toBeInTheDocument()
    expect(screen.queryByText(/You cannot decide/)).not.toBeInTheDocument()
  })

  it('explains a decision someone else made first', async () => {
    open(
      { evaluation: passedChecks },
      { [`PATCH ${PATH}`]: () => json({ detail: { error: 'proposal_not_open' } }, 409) },
    )
    const user = userEvent.setup()
    await user.click((await inHeader()).getByRole('button', { name: 'Reject' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Reject this proposal?' }))
    await user.click(dialog.getByRole('button', { name: 'Reject' }))
    expect(await screen.findByText(/Someone decided this proposal already/)).toBeInTheDocument()
  })
  const editResult = (checks: string) =>
    json({ proposal: detail({ status: 'drafted' }), retired_checks: 1, checks })

  const openEditDialog = async () => {
    const user = userEvent.setup()
    const heading = await screen.findByText('Next step: Reject, or edit and re-check')
    const noteBox = heading.closest<HTMLElement>('.note')
    if (!noteBox) throw new Error('no note')
    await user.click(within(noteBox).getByRole('button', { name: 'Edit statement' }))
    return { user, dialog: within(screen.getByRole('dialog', { name: 'Edit the statement' })) }
  }

  it('edits the statement from the failed-checks note and sends the one it started from', async () => {
    open(
      { status: 'unverified', evaluation: failedChecks },
      { [`PUT ${PATH}/statement`]: () => editResult('queued') },
    )
    const { user, dialog } = await openEditDialog()
    const save = dialog.getByRole('button', { name: 'Save and re-check' })
    expect(save).toHaveAttribute('aria-disabled', 'true')
    const statement = dialog.getByLabelText('Statement')
    await user.clear(statement)
    await user.type(statement, 'Bench means a start date in the past')
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    await waitFor(async () =>
      expect(await bodyOf('PUT', `${PATH}/statement`)).toMatchObject({
        statement: 'Bench means a start date in the past',
        expected_statement: proposal().statement,
      }),
    )
    expect(await screen.findByText(/The checks run again on the new statement/)).toBeInTheDocument()
  })

  it('blocks saving an empty or whitespace statement', async () => {
    open({ status: 'unverified', evaluation: failedChecks })
    const { user, dialog } = await openEditDialog()
    await user.clear(dialog.getByLabelText('Statement'))
    await user.type(dialog.getByLabelText('Statement'), '   ')
    expect(dialog.getByRole('button', { name: 'Save and re-check' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('says the checks wait when the budget is spent', async () => {
    open(
      { status: 'unverified', evaluation: failedChecks },
      { [`PUT ${PATH}/statement`]: () => editResult('budget_spent') },
    )
    const { user, dialog } = await openEditDialog()
    await user.type(dialog.getByLabelText('Statement'), ' again')
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(await screen.findByText(/check budget is spent/)).toBeInTheDocument()
  })

  it('explains an edit someone else made first and closes the dialog', async () => {
    open(
      { status: 'unverified', evaluation: failedChecks },
      { [`PUT ${PATH}/statement`]: () => json({ detail: { error: 'statement_changed' } }, 409) },
    )
    const { user, dialog } = await openEditDialog()
    await user.type(dialog.getByLabelText('Statement'), ' again')
    await user.click(dialog.getByRole('button', { name: 'Save and re-check' }))
    expect(await screen.findByText(/Someone edited this statement meanwhile/)).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Edit the statement' })).not.toBeInTheDocument(),
    )
  })

  it('offers Edit statement in the menu of a ready proposal, not of a decided or running one', async () => {
    open({ status: 'verified', evaluation: passedChecks })
    const user = userEvent.setup()
    await user.click((await inHeader()).getByRole('button', { name: /More actions/ }))
    expect(screen.getByRole('menuitem', { name: 'Edit statement' })).toBeInTheDocument()
  })

  it('offers no edit to a viewer who cannot decide or once decided', async () => {
    open({ evaluation: failedChecks, status: 'unverified', can_decide: false })
    await screen.findByText('Next step: Reject, or edit and re-check')
    expect(screen.queryByRole('button', { name: 'Edit statement' })).not.toBeInTheDocument()
  })

  it('shows no edit while the checks are running', async () => {
    open({ status: 'evaluating' })
    const user = userEvent.setup()
    await screen.findByText('Next step: Wait for the checks')
    await user.click((await inHeader()).getByRole('button', { name: /More actions/ }))
    expect(screen.queryByRole('menuitem', { name: 'Edit statement' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit statement' })).not.toBeInTheDocument()
  })

  it('renders markdown in the statement without raw HTML', async () => {
    open({
      statement: '**bold** <img src=x onerror=alert(1)>',
      status: 'unverified',
      evaluation: failedChecks,
    })
    expect(await screen.findByText('bold')).toBeInTheDocument()
    expect(screen.queryByText(/\*\*bold\*\*/)).not.toBeInTheDocument()
    expect(document.querySelector('img[src="x"]')).toBeNull()
  })

  it('shows the first wording of an edited statement', async () => {
    open({
      original_statement: 'First wording.',
      statement: 'Second wording.',
      status: 'unverified',
    })
    expect(await screen.findByText('First wording.')).toBeInTheDocument()
    expect(screen.getByText('Second wording.')).toBeInTheDocument()
  })

  it('links the conversation only when the server gave a link, and renders the quote as Markdown', async () => {
    const evidence = (id: string, conversation_url: string | null) => ({
      id,
      evidence_kind: 'signal',
      source: 'chat',
      thread_id: id,
      user_id: 'u1',
      user_name: 'Dana Novak',
      signal_kind: null,
      statement: 'Bench.',
      evidence_quote: 'It is **the flag** with `is_bench` ![x](https://evil.example/p.png)',
      conversation_end: null,
      legacy_item_id: null,
      conversation_url,
    })
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () =>
        json({
          ...proposal(),
          evidence: [evidence('c1', '/chat?session=c1'), evidence('c2', null)],
          verification: null,
        }),
      'GET /api/memory/checks': () => json({ checks: [] }),
    })
    await screen.findAllByText('is_bench')
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'))
    expect(hrefs.filter((href) => href?.startsWith('/chat?session='))).toEqual(['/chat?session=c1'])
    expect(document.querySelector('img')).toBeNull()
  })

  const FINANCE_FILTER = '?f=%7B%22domain%22%3A%5B%22Finance%22%5D%7D'
  type WaitingPages = Partial<Record<string, Record<string, unknown>[][]>>
  const rejectInFilter = async (waiting: Record<string, unknown>[] | WaitingPages) => {
    const pages: WaitingPages = Array.isArray(waiting) ? { memory: [waiting] } : waiting
    const router = renderAt(`/admin/improvement/proposals/prop_1${FINANCE_FILTER}`, {
      [`GET ${PATH}`]: () => json(detail({ evaluation: passedChecks })),
      'GET /api/memory/checks': () => json({ checks: [] }),
      [`PATCH ${PATH}`]: () => json({ proposal: detail({ status: 'rejected' }), item: null }),
      'GET /api/memory/proposals': (req) => {
        const params = new URL(req.url).searchParams
        const kind = params.get('target_kind') ?? ''
        const index = Number(params.get('cursor') ?? 0)
        const ofKind = pages[kind] ?? []
        return json({
          proposals: (ofKind[index] ?? []).map((row) => proposal({ target_kind: kind, ...row })),
          next_cursor: index + 1 < ofKind.length ? String(index + 1) : null,
          status_counts: {},
        })
      },
    })
    const user = userEvent.setup()
    await user.click((await inHeader()).getByRole('button', { name: 'Reject' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Reject this proposal?' }))
    await user.click(dialog.getByRole('button', { name: 'Reject' }))
    return router
  }

  it('opens the next waiting proposal in the same filter after a decision', async () => {
    const router = await rejectInFilter([
      { id: 'prop_newer', created_at: '2026-10-11T09:00:00Z' },
      { id: 'prop_sales', created_at: '2026-10-09T09:00:00Z', domain_ids: ['md_sales'] },
      { id: 'prop_next', created_at: '2026-10-08T09:00:00Z' },
    ])
    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/admin/improvement/proposals/prop_next'),
    )
    expect(router.state.location.search).toEqual({ f: { domain: ['Finance'] } })
  })

  it('returns to the filtered list when the filter has nothing left', async () => {
    const router = await rejectInFilter([
      { id: 'prop_sales', created_at: '2026-10-09T09:00:00Z', domain_ids: ['md_sales'] },
    ])
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/improvement'))
    expect(router.state.location.search).toEqual({ f: { domain: ['Finance'] } })
  })

  it('finds a newer semantic proposal on a later page before an older memory one', async () => {
    const router = await rejectInFilter({
      memory: [[{ id: 'prop_memory', created_at: '2026-10-01T09:00:00Z' }]],
      semantic_model: [
        [{ id: 'prop_semantic_newer', created_at: '2026-10-12T09:00:00Z' }],
        [{ id: 'prop_semantic_next', created_at: '2026-10-09T09:00:00Z' }],
      ],
    })
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(
        '/admin/improvement/proposals/prop_semantic_next',
      ),
    )
  })
})
