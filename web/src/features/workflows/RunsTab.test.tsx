import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  RUN_LIVE,
  RUN_LIVE_DETAIL,
  RUN_TEST,
  RUN_TEST_DETAIL,
  RUNS_SUMMARY,
  SHOW,
  WF_ID,
} from './testing/fixtures'
import { RUNS_PAGE } from './keys'
import { startedBy, stepName } from './runs'
import * as harness from './testing/harness'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))
vi.mock('./keys', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./keys')>()),
  RUNS_PAGE: 5,
}))

stubFetch()

const RUNS = `/workflows/${WF_ID}?tab=runs&all=1`
const RUN_LINK = (runId: string) => `/workflows/${WF_ID}?tab=runs&run=${runId}`
const RUNS_PATH = `/api/workflows/${WF_ID}/runs`
const EDITOR = { id: 'u-editor', email: 'editor@example.com' }

const runList = () => screen.findByRole('list', { name: 'Runs' })
const openSteps = async () => {
  fireEvent.click(await screen.findByRole('button', { name: 'Steps as a list' }))
}
const openRun = async (name: RegExp) => {
  const list = await runList()
  fireEvent.click(within(list).getAllByRole('link', { name })[0]!)
  const router = harness.latestRouter!
  await waitFor(() => expect((router.state.location.search as { run?: string }).run).toBeTruthy())
  expect(router.state.location.search).toMatchObject({ tab: 'runs' })
  await screen.findByText('Read the run as text')
  await openSteps()
}
const backToRuns = async () => {
  await userEvent.click(screen.getByRole('link', { name: 'All runs' }))
  return runList()
}
const openMenu = async () => {
  const trigger = await screen.findByRole('button', { name: /^More actions for/ })
  trigger.focus()
  fireEvent.keyDown(trigger, { key: 'Enter' })
}
const manyRuns = (from: number, count: number) =>
  Array.from({ length: count }, (_, i) => ({ ...RUN_TEST, id: `run-${from + i}` }))

describe('Workflow runs', () => {
  it('shows the summary above the list and titles runs by mode', async () => {
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}/summary`]: () => json({ ...RUNS_SUMMARY, runs: 6 }),
    })
    const list = await runList()
    expect(await screen.findByText('Steps run')).toBeInTheDocument()
    expect(screen.getByText('$1.50')).toBeInTheDocument()
    expect(within(list).getAllByText('Test run')).toHaveLength(1)
    expect(within(list).getAllByText('Live run')).toHaveLength(1)
    expect(within(list).queryByText('Test')).toBeNull()
  })

  it('shows the summary row for a handful of runs too', async () => {
    renderAt(RUNS)
    await runList()
    await waitFor(() => expect(requestsTo('GET', `${RUNS_PATH}/summary`).length).toBeGreaterThan(0))
    expect(await screen.findByText('Steps run')).toBeInTheDocument()
  })

  it('folds consecutive live failures with the same reason into one row that opens to the runs', async () => {
    const failed = (id: string) => ({
      ...RUN_LIVE,
      id,
      state: 'failed',
      failure_reason: 'An approval was refused.',
      finished_at: '2026-10-27T08:05:00Z',
    })
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: () => json({ data: [failed('f3'), failed('f2'), failed('f1')] }),
    })
    const list = await runList()
    const fold = within(list).getByRole('button', { name: /Failed 3× since/ })
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    fireEvent.click(fold)
    expect(
      await within(list).findAllByRole('button', { name: /Live run · Schedule · / }),
    ).toHaveLength(3)
  })

  it('says on the row what a waiting, rejected or failed run is, and never shows the raw error', async () => {
    const secret = 'token sk-secret leaked from the source'
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: () =>
        json({
          data: [
            { ...RUN_LIVE, id: 'r-wait', state: 'waiting_for_approval' },
            { ...RUN_LIVE, id: 'r-rej', state: 'rejected', error: secret },
            {
              ...RUN_TEST,
              id: 'r-fail',
              state: 'failed',
              error: secret,
              failure_reason: 'A step failed.',
            },
          ],
        }),
    })
    const list = await runList()
    expect(within(list).getByText(/Waiting for someone to approve an action\./)).toBeInTheDocument()
    expect(within(list).getByText(/Rejected/)).toBeInTheDocument()
    expect(within(list).getByText(/A step failed\./)).toBeInTheDocument()
    expect(screen.queryByText(/sk-secret/)).toBeNull()
  })

  it('keeps the filters in the address and asks the server for them', async () => {
    renderAt(`${RUNS}&mode=test&status=failed,running`)
    await runList()
    await waitFor(() => {
      const filtered = requestsTo('GET', RUNS_PATH)
        .map((request) => new URL(request.url).searchParams)
        .find((params) => params.get('mode') === 'test')
      expect(filtered?.getAll('status')).toEqual(['running', 'failed'])
      expect(filtered?.get('since')).toBeTruthy()
    })
    const summary = requestsTo('GET', `${RUNS_PATH}/summary`).at(-1)!
    expect(new URL(summary.url).searchParams.getAll('status')).toEqual(['running', 'failed'])
  })

  it('tells a workflow that never ran from a filter that matches nothing', async () => {
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: () => json({ data: [] }),
      [`GET ${RUNS_PATH}/summary`]: () =>
        json({ ...RUNS_SUMMARY, runs: 0, has_runs: false, total_usd: '0', average_usd: null }),
    })
    expect(await screen.findByText(/has not run yet/)).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Views' })).toBeNull()
  })

  it('never says a workflow has not run when the summary failed', async () => {
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: () => json({ data: [] }),
      [`GET ${RUNS_PATH}/summary`]: () => json({ detail: 'boom' }, 500),
    })
    expect(await screen.findByText('The summary is not available')).toBeInTheDocument()
    expect(screen.queryByText(/has not run yet/)).toBeNull()
    expect(screen.getByRole('navigation', { name: 'Views' })).toBeInTheDocument()
  })

  it('keeps the toolbar and offers to clear the filters when nothing matches', async () => {
    renderAt(`${RUNS}&mode=live`, {
      [`GET ${RUNS_PATH}`]: () => json({ data: [] }),
      [`GET ${RUNS_PATH}/summary`]: () =>
        json({ ...RUNS_SUMMARY, runs: 0, total_usd: '0', average_usd: null }),
    })
    expect(await screen.findByText('No runs match these filters.')).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Views' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(screen.queryByText('No runs match these filters.')).toBeNull())
  })

  it('labels live and test runs and opens one to show how a test run went', async () => {
    renderAt(RUNS)
    const list = await runList()
    expect(within(list).getAllByRole('link')).toHaveLength(2)
    expect(within(list).getAllByRole('button', { name: /^More for/ })).toHaveLength(2)
    expect(within(list).getByRole('link', { name: /Schedule/ })).toHaveAttribute(
      'href',
      expect.stringContaining('run='),
    )
    fireEvent.click(within(list).getByRole('link', { name: /Test/ }))
    await waitFor(() =>
      expect(harness.latestRouter!.state.location.search).toMatchObject({
        tab: 'runs',
        run: RUN_TEST.id,
      }),
    )
    await openSteps()
    expect(await screen.findByText('Escalate')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/Nothing was sent for slack.post_message/)).toBeInTheDocument()
  })

  const withPlanned = (planned: unknown) => ({
    ...RUN_TEST_DETAIL,
    steps: RUN_TEST_DETAIL.steps.map((step) =>
      step.step_path === 'notify' ? { ...step, decision: { ...step.decision, planned } } : step,
    ),
  })

  it('shows what a test run planned to send, and that nothing was sent', async () => {
    renderAt(RUNS, {
      [`GET /api/workflow-runs/${RUN_TEST.id}`]: () =>
        json(
          withPlanned({
            payload: {
              contract: 'slack.post_message',
              input: { text: 'Cloud cost is up 12% this week' },
            },
            destination: { channel: 'C-finance' },
          }),
        ),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText('Planned in this test')).toBeInTheDocument()
    expect(screen.getByText('Cloud cost is up 12% this week')).toBeInTheDocument()
    expect(screen.getByText('C-finance')).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { name: 'What this test would have sent' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Exactly what is sent')).toBeNull()
    expect(screen.queryByText('Simulated receipt')).toBeNull()
  })

  it('says a planned action was too large to keep and shows its hash', async () => {
    renderAt(RUNS, {
      [`GET /api/workflow-runs/${RUN_TEST.id}`]: () =>
        json(
          withPlanned({
            too_large: true,
            bytes: 300000,
            characters: 200000,
            payload_hash: 'abc123',
          }),
        ),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/Too large to show \(293 KB\)/)).toBeInTheDocument()
    expect(screen.getByText(/Live runs still check permissions/)).toBeInTheDocument()
    expect(screen.queryByText('Simulated receipt')).toBeNull()
    fireEvent.click(screen.getByText('Show technical details'))
    expect(screen.getByText(/abc123/)).toBeInTheDocument()
  })

  it.each([
    ['an array', ['x']],
    ['a string', 'x'],
  ])('falls back to the old view when planned is %s', async (_name, planned) => {
    renderAt(RUNS, {
      [`GET /api/workflow-runs/${RUN_TEST.id}`]: () => json(withPlanned(planned)),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/Nothing was sent for slack.post_message/)).toBeInTheDocument()
    expect(screen.queryByText('Planned in this test')).toBeNull()
  })

  it('keeps the old view for a test run stored without a planned action', async () => {
    renderAt(RUNS)
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/Nothing was sent for slack.post_message/)).toBeInTheDocument()
    expect(screen.queryByText('Planned in this test')).toBeNull()
  })

  it('shows the attempts and receipts of a live step and cancels an open run after confirming', async () => {
    let cancelled = false
    renderAt(RUNS, {
      'POST /api/workflow-runs/run-live/cancel': () => {
        cancelled = true
        return json({ run_id: 'run-live', state: 'cancelling', already_finished: false })
      },
    })
    await openRun(/Schedule/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/1: Accepted/)).toBeInTheDocument()
    expect(screen.getByText(/reference slack-123/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Stop run' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', '/api/workflow-runs/run-live/cancel')).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, stop the run' }))
    await waitFor(() => expect(cancelled).toBe(true))
  })

  it('runs a failed live run again from its failed step after listing the steps it takes over', async () => {
    const failed = { ...RUN_LIVE, state: 'failed', error: 'step publish failed' }
    renderAt(RUNS, {
      'GET /api/workflow-runs/run-live': () =>
        json({
          ...RUN_LIVE_DETAIL,
          run: failed,
          console: {
            initiator_name: null,
            progress: { finished: 1, current: [], counts: {} },
            activity: [],
            activity_truncated: false,
            rerun: { run_id: null, allowed: true, problem: null, takes_over: ['sr-live-notify'] },
          },
        }),
      'POST /api/workflow-runs/run-live/rerun': () =>
        json(
          {
            ...RUN_LIVE,
            id: 'run-again',
            trigger_kind: 'rerun',
            rerun_of_run_id: 'run-live',
            created: true,
            takes_over: [{ step_path: 'notify', branch: '', iteration: 0 }],
          },
          201,
        ),
    })
    await openRun(/Schedule/)
    fireEvent.click(await screen.findByRole('button', { name: 'Run again from the failed step' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Notify')).toBeInTheDocument()
    expect(requestsTo('POST', '/api/workflow-runs/run-live/rerun')).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Run again' }))
    await waitFor(() =>
      expect(requestsTo('POST', '/api/workflow-runs/run-live/rerun')).toHaveLength(1),
    )
  })

  it('lets a person settle an action whose outcome is unknown after confirming', async () => {
    const invocation = (canReconcile: boolean) => ({
      ...RUN_LIVE_DETAIL.invocations[0]!,
      state: 'outcome_unknown',
      can_reconcile: canReconcile,
      receipts: [{ id: 'rec-1', state: 'unknown', provider_ref: null }],
    })
    const path = '/api/workflow-runs/run-live/invocations/inv-1/reconcile'
    renderAt(RUNS, {
      'GET /api/workflow-runs/run-live': () =>
        json({ ...RUN_LIVE_DETAIL, invocations: [invocation(true)] }),
      [`POST ${path}`]: () =>
        json({
          run_id: 'run-live',
          invocation_id: 'inv-1',
          state: 'succeeded',
          receipt_state: 'reconciled_accepted',
          already_decided: false,
        }),
    })
    await openRun(/Schedule/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    fireEvent.click(await screen.findByRole('button', { name: 'Carry on, it was sent' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', path)).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, it was sent' }))
    await waitFor(() => expect(requestsTo('POST', path)).toHaveLength(1))
    expect(await bodyOf('POST', path)).toEqual({ outcome: 'accepted' })
  })

  it('does not offer the buttons to someone who may not settle it', async () => {
    renderAt(RUNS, {
      'GET /api/workflow-runs/run-live': () =>
        json({
          ...RUN_LIVE_DETAIL,
          invocations: [
            { ...RUN_LIVE_DETAIL.invocations[0]!, state: 'outcome_unknown', can_reconcile: false },
          ],
        }),
    })
    await openRun(/Schedule/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    expect(await screen.findByText(/can settle this/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Carry on, it was sent' })).toBeNull()
  })

  it('says under the tabs that a run waits for you, and leaves it to that run once it is shown', async () => {
    const { unmount } = renderAt(`/workflows/${WF_ID}?tab=diagram`)
    expect(await screen.findByRole('link', { name: /Waiting for you/ })).toHaveAttribute(
      'href',
      RUN_LINK(RUN_LIVE.id),
    )
    expect(screen.queryByRole('link', { name: 'Open' })).toBeNull()
    unmount()
    renderAt(RUN_LINK(RUN_LIVE.id))
    await screen.findByText('Read the run as text')
    expect(screen.queryByRole('link', { name: /Waiting for you/ })).toBeNull()
  })

  it('opens a run from its link, and All runs lists the runs', async () => {
    renderAt(RUN_LINK(RUN_TEST.id))
    await screen.findByText('Read the run as text')
    expect(harness.latestRouter!.state.location.search).toMatchObject({
      tab: 'runs',
      run: RUN_TEST.id,
    })
    await backToRuns()
    expect(screen.queryByRole('button', { name: 'Steps as a list' })).toBeNull()
  })

  it('names who refused an approval and why, by the step title, with the fixes in the note', async () => {
    const failed = { ...RUN_LIVE, state: 'failed', error: 'approval denied for step notify' }
    renderAt(RUNS, {
      'GET /api/workflow-runs/run-live': () =>
        json({
          ...RUN_LIVE_DETAIL,
          run: failed,
          steps: RUN_LIVE_DETAIL.steps.map((step) => ({
            ...step,
            state: 'failed',
            decision: { error: 'approval denied' },
            approval: {
              outcome: 'denied',
              decided_via: 'person',
              decided_by_name: 'Dana',
              agent_slug: null,
              reason: 'wrong recipient',
              decided_at: '2026-10-27T08:00:03Z',
            },
          })),
        }),
    })
    await openRun(/Schedule/)
    expect((await screen.findAllByText(/Dana refused 'Notify'/)).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/wrong recipient/).length).toBeGreaterThan(0)
    expect(screen.queryByText(/approval denied for step notify/)).toBeNull()
    expect(screen.queryByText('What is happening')).toBeNull()
  })

  it('keeps a disabled Stop in its slot for a run that has finished', async () => {
    renderAt(RUNS)
    await openRun(/Test/)
    expect(screen.getByRole('button', { name: 'Stop run' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
  })

  it('starts a test run and opens it', async () => {
    renderAt(RUNS, {
      [`POST /api/workflows/${WF_ID}/test-runs`]: () => json({ ...RUN_TEST, created: true }, 201),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Start test run' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/test-runs`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/test-runs`)).toEqual({})
    await waitFor(() =>
      expect(harness.latestRouter!.state.location.search).toMatchObject({
        tab: 'runs',
        run: RUN_TEST.id,
      }),
    )
  })

  it('starts a test run from a step of a finished run, seeded with that run', async () => {
    renderAt(RUNS, {
      [`POST /api/workflows/${WF_ID}/test-runs`]: () => json({ ...RUN_TEST, created: true }, 201),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    fireEvent.click(await screen.findByRole('button', { name: 'Run from this step' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/test-runs`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/test-runs`)).toEqual({
      from_step: 'notify',
      seed_run_id: RUN_TEST.id,
    })
  })

  it('replays a run on the active version and sends the activation it was shown', async () => {
    renderAt(RUNS, {
      [`POST /api/workflows/${WF_ID}/test-runs`]: () => json({ ...RUN_TEST, created: true }, 201),
    })
    await openRun(/Test/)
    await openMenu()
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Replay as test run' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/test-runs`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/test-runs`)).toEqual({
      replay_run_id: RUN_TEST.id,
      expected_activation_id: 'a-1',
    })
  })

  it('offers no replay on a run that belongs to another run', async () => {
    renderAt(RUNS, {
      [`GET /api/workflow-runs/${RUN_TEST.id}`]: () =>
        json({ ...RUN_TEST_DETAIL, run: { ...RUN_TEST, parent_run_id: RUN_LIVE.id } }),
    })
    await openRun(/Test/)
    await screen.findByText('Escalate')
    await openMenu()
    expect(screen.queryByRole('menuitem', { name: 'Replay as test run' })).toBeNull()
  })

  it('offers no replay when the address names a nested run and the detail shows its root', async () => {
    renderAt(RUN_LINK('run-child'), {
      'GET /api/workflow-runs/run-child': () => json(RUN_TEST_DETAIL),
    })
    await openSteps()
    await screen.findByText('Escalate')
    await openMenu()
    expect(screen.queryByRole('menuitem', { name: 'Replay as test run' })).toBeNull()
  })

  it('does not offer to run from a step once another activation is the active one', async () => {
    renderAt(RUNS, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, active_activation_id: 'a-2' }),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    await screen.findByText(/Nothing was sent for slack.post_message/)
    expect(screen.queryByRole('button', { name: 'Run from this step' })).toBeNull()
  })

  it('hides the start buttons from someone who is not the owner', async () => {
    renderAt(RUNS, {}, EDITOR)
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/i }))
    await screen.findByText(/Nothing was sent for slack.post_message/)
    expect(screen.queryByRole('button', { name: 'Run from this step' })).toBeNull()
    await openMenu()
    expect(screen.queryByRole('menuitem', { name: 'Replay as test run' })).toBeNull()
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    await backToRuns()
    expect(screen.queryByRole('button', { name: 'Start test run' })).toBeNull()
  })

  it('shows no runs to a reader the API refuses', async () => {
    renderAt(
      RUNS,
      {
        [`GET ${RUNS_PATH}`]: () =>
          json({ detail: { error: 'insufficient_level', message: 'no' } }, 403),
      },
      EDITOR,
    )
    expect(
      await screen.findByText('Only an Editor of this workflow can see its runs.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Runs' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Start test run' })).toBeNull()
  })

  it('does not open a run of another workflow under this workflow', async () => {
    renderAt(RUN_LINK('run-foreign'), {
      'GET /api/workflow-runs/run-foreign': () =>
        json({
          ...RUN_TEST_DETAIL,
          run: { ...RUN_TEST, id: 'run-foreign', artifact_id: 'wf-other', state: 'running' },
        }),
    })
    await waitFor(() =>
      expect((harness.latestRouter!.state.location.search as { run?: string }).run).toBeUndefined(),
    )
    expect(screen.queryByRole('button', { name: 'Stop run' })).toBeNull()
  })

  it('words each run as D32 does: a finished run found something, a failed one failed', async () => {
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: () =>
        json({
          data: [
            { ...RUN_TEST, id: 'ok' },
            { ...RUN_TEST, id: 'bad', state: 'failed' },
          ],
        }),
    })
    const items = within(await runList()).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]!.querySelector('.status-mark')?.getAttribute('data-tone')).toBe('found')
    expect(items[1]!.querySelector('.status-mark')?.getAttribute('data-tone')).toBe('failed')
  })

  it('loads older runs after the newest page, keyed on the last run shown', async () => {
    const first = manyRuns(0, RUNS_PAGE)
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: (req) =>
        new URL(req.url).searchParams.get('before')
          ? json({ data: manyRuns(RUNS_PAGE, 3) })
          : json({ data: first }),
    })
    const list = await runList()
    expect(within(list).getAllByRole('listitem')).toHaveLength(RUNS_PAGE)
    fireEvent.click(screen.getByRole('button', { name: 'Load older runs' }))
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(RUNS_PAGE + 3))
    const asked = requestsTo('GET', RUNS_PATH).map((r) => new URL(r.url).searchParams.get('before'))
    expect(asked).toContain(`run-${RUNS_PAGE - 1}`)
    expect(screen.queryByRole('button', { name: 'Load older runs' })).toBeNull()
  })

  it('ignores an older page that arrives after the filter went away and came back', async () => {
    let release: (() => void) | undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    const { router } = renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: async (req) => {
        if (!new URL(req.url).searchParams.get('before'))
          return json({ data: manyRuns(0, RUNS_PAGE) })
        await gate
        return json({ data: manyRuns(RUNS_PAGE, 3) })
      },
    })
    await runList()
    fireEvent.click(await screen.findByRole('button', { name: 'Load older runs' }))
    await waitFor(() =>
      expect(
        requestsTo('GET', RUNS_PATH).some((r) => new URL(r.url).searchParams.has('before')),
      ).toBe(true),
    )
    await act(() => router.navigate({ href: `${RUNS}&mode=test` }))
    await waitFor(() => expect(requestsTo('GET', RUNS_PATH).length).toBeGreaterThan(2))
    await act(() => router.navigate({ href: RUNS }))
    await waitFor(() =>
      expect(
        within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('listitem'),
      ).toHaveLength(RUNS_PAGE),
    )
    await act(async () => {
      release?.()
      await new Promise((resolve) => setTimeout(resolve, 50))
    })
    expect(within(await runList()).getAllByRole('listitem')).toHaveLength(RUNS_PAGE)
  })

  it('drops loaded older pages when the newest page changes, so no run goes missing', async () => {
    let newest = manyRuns(2 * RUNS_PAGE, RUNS_PAGE).reverse()
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: (req) =>
        new URL(req.url).searchParams.get('before')
          ? json({ data: manyRuns(1, RUNS_PAGE).reverse() })
          : json({ data: newest }),
    })
    const list = await runList()
    fireEvent.click(await screen.findByRole('button', { name: 'Load older runs' }))
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(2 * RUNS_PAGE))
    newest = [{ ...RUN_TEST, id: `run-${3 * RUNS_PAGE}` }, ...newest.slice(0, RUNS_PAGE - 1)]
    await act(() => harness.latestRouter!.navigate({ href: RUN_LINK('run-1') }))
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Runs' })).toBeNull())
    await act(() => harness.latestRouter!.navigate({ href: RUNS }))
    const refreshed = await runList()
    await waitFor(() => expect(within(refreshed).getAllByRole('listitem')).toHaveLength(RUNS_PAGE))
    expect(screen.getByRole('button', { name: 'Load older runs' })).toBeInTheDocument()
  })

  describe('while a run is open', () => {
    afterEach(() => vi.useRealTimers())

    it('keeps refreshing the list after every run has finished, so new runs appear', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      let open = true
      renderAt(RUNS, {
        [`GET ${RUNS_PATH}`]: () =>
          json({ data: [open ? RUN_LIVE : { ...RUN_LIVE, state: 'succeeded' }] }),
      })
      await runList()
      const asked = () => requestsTo('GET', RUNS_PATH).length
      const first = asked()
      open = false
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_500)
      })
      await waitFor(() => expect(asked()).toBeGreaterThan(first))
      const settled = asked()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000)
      })
      expect(asked()).toBeGreaterThan(settled)
    })
  })
})

describe('Workflow run labels', () => {
  const step = (step_path: string, branch: string, iteration = 0) => ({
    step_path,
    branch,
    iteration,
  })

  it('names a step in plain words with its repeat context', () => {
    expect(stepName(step('publish', 'round~0/'))).toBe('Publish · round 1')
    expect(stepName(step('draft', 'round~1/', 1))).toBe('Draft · round 2')
    expect(stepName(step('notify', 'loop[2]/', 2))).toBe('Notify · item 3')
    expect(stepName(step('notify', 'slack/'))).toBe('Notify · branch slack')
    expect(stepName(step('read', ''))).toBe('Read')
  })

  it('says who started a run in one phrase', () => {
    const run = { trigger_kind: 'manual', initiator_name: 'Petr', initiator_user_id: 'u' }
    expect(startedBy(run)).toBe('Petr, by hand')
    expect(startedBy({ ...run, trigger_kind: 'schedule' })).toBe('Schedule')
    expect(startedBy({ ...run, trigger_kind: 'webhook' })).toBe('Webhook')
    expect(startedBy({ ...run, trigger_kind: 'nested' })).toBe('Another workflow')
  })

  it('shows a single Started by fact in run detail', async () => {
    renderAt(RUNS, {
      [`GET /api/workflow-runs/${RUN_TEST.id}`]: () =>
        json({
          ...RUN_TEST_DETAIL,
          console: {
            initiator_name: 'Petr',
            progress: { finished: 0, current: [], counts: {} },
            activity: [],
            activity_truncated: false,
            budget: null,
          },
        }),
    })
    await openRun(/Test/)
    fireEvent.click(await screen.findByRole('button', { name: 'Details' }))
    expect(await screen.findAllByText('Started by')).toHaveLength(1)
    expect(screen.getByText('Petr, by hand')).toBeInTheDocument()
  })
})
