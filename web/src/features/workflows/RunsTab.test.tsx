import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  RUN_LIVE,
  RUN_LIVE_DETAIL,
  RUN_TEST,
  RUN_TEST_DETAIL,
  SHOW,
  WF_ID,
} from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/ProseBlocks', () => ({
  DiagramFigure: ({ source }: { source: string }) => <pre>{source}</pre>,
}))

stubFetch()

const RUNS = `/workflows/${WF_ID}?tab=runs`
const RUNS_PATH = `/api/workflows/${WF_ID}/runs`
const EDITOR = { id: 'u-editor', email: 'editor@example.com' }

const runList = () => screen.findByRole('list', { name: 'Runs' })
const openRun = async (name: RegExp) => {
  const list = await runList()
  fireEvent.click(within(list).getAllByRole('button', { name })[0]!)
  await screen.findByRole('button', { name: 'All runs' })
}
const manyRuns = (from: number, count: number) =>
  Array.from({ length: count }, (_, i) => ({ ...RUN_TEST, id: `run-${from + i}` }))

describe('Workflow runs', () => {
  it('labels live and test runs and opens one to show how a test run went', async () => {
    renderAt(RUNS)
    const list = await runList()
    expect(within(list).getAllByRole('button')).toHaveLength(2)
    expect(within(list).getByRole('button', { name: /Live run/ })).toBeInTheDocument()
    fireEvent.click(within(list).getByRole('button', { name: /Test run/ }))
    expect(await screen.findByText('escalate')).toBeInTheDocument()
    expect(requestsTo('GET', `/api/workflow-runs/${RUN_TEST.id}`)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /notify/ }))
    expect(await screen.findByText(/Nothing was sent for slack.post_message/)).toBeInTheDocument()
  })

  it('shows the attempts and receipts of a live step and cancels an open run after confirming', async () => {
    let cancelled = false
    renderAt(RUNS, {
      'POST /api/workflow-runs/run-live/cancel': () => {
        cancelled = true
        return json({ run_id: 'run-live', state: 'cancelling', already_finished: false })
      },
    })
    await openRun(/Live run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    expect(await screen.findByText(/1: Accepted/)).toBeInTheDocument()
    expect(screen.getByText(/reference slack-123/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', '/api/workflow-runs/run-live/cancel')).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, cancel the run' }))
    await waitFor(() => expect(cancelled).toBe(true))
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
    await openRun(/Live run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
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
    await openRun(/Live run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    expect(await screen.findByText(/can settle this/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Carry on, it was sent' })).toBeNull()
  })

  it('reopens the run named in the address and refreshes the list when going back', async () => {
    renderAt(`${RUNS}&run=${RUN_TEST.id}`)
    await screen.findByRole('button', { name: 'All runs' })
    const before = requestsTo('GET', RUNS_PATH).length
    fireEvent.click(screen.getByRole('button', { name: 'All runs' }))
    await runList()
    await waitFor(() => expect(requestsTo('GET', RUNS_PATH).length).toBeGreaterThan(before))
  })

  it('offers no Cancel for a run that has finished', async () => {
    renderAt(RUNS)
    await openRun(/Test run/)
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull()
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
    expect(await screen.findByRole('button', { name: 'All runs' })).toBeInTheDocument()
  })

  it('starts a test run from a step of a finished run, seeded with that run', async () => {
    renderAt(RUNS, {
      [`POST /api/workflows/${WF_ID}/test-runs`]: () => json({ ...RUN_TEST, created: true }, 201),
    })
    await openRun(/Test run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Run from this step' }))
    await waitFor(() =>
      expect(requestsTo('POST', `/api/workflows/${WF_ID}/test-runs`)).toHaveLength(1),
    )
    expect(await bodyOf('POST', `/api/workflows/${WF_ID}/test-runs`)).toEqual({
      from_step: 'notify',
      seed_run_id: RUN_TEST.id,
    })
  })

  it('does not offer to run from a step once another activation is the active one', async () => {
    renderAt(RUNS, {
      [`GET /api/workflows/${WF_ID}`]: () => json({ ...SHOW, active_activation_id: 'a-2' }),
    })
    await openRun(/Test run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    await screen.findByText(/Nothing was sent for slack.post_message/)
    expect(screen.queryByRole('button', { name: 'Run from this step' })).toBeNull()
  })

  it('hides the start buttons from someone who is not the owner', async () => {
    renderAt(RUNS, {}, EDITOR)
    await openRun(/Test run/)
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    await screen.findByText(/Nothing was sent for slack.post_message/)
    expect(screen.queryByRole('button', { name: 'Run from this step' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'All runs' }))
    await runList()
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
    await waitFor(() => expect(requestsTo('GET', RUNS_PATH)).toHaveLength(1))
    expect(screen.queryByRole('list', { name: 'Runs' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Start test run' })).toBeNull()
  })

  it('does not open a run of another workflow under this workflow', async () => {
    renderAt(`${RUNS}&run=run-foreign`, {
      'GET /api/workflow-runs/run-foreign': () =>
        json({
          ...RUN_TEST_DETAIL,
          run: { ...RUN_TEST, id: 'run-foreign', artifact_id: 'wf-other', state: 'running' },
        }),
    })
    await runList()
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'All runs' })).toBeNull()
  })

  it('leaves finished runs unmarked and marks the ones that need attention', async () => {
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
    expect(items[0]!.querySelector('.status-mark')).toBeNull()
    expect(items[1]!.querySelector('.status-mark')).not.toBeNull()
  })

  it('loads older runs after the newest page, keyed on the last run shown', async () => {
    const first = manyRuns(0, 50)
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: (req) =>
        new URL(req.url).searchParams.get('before')
          ? json({ data: manyRuns(50, 3) })
          : json({ data: first }),
    })
    const list = await runList()
    expect(within(list).getAllByRole('listitem')).toHaveLength(50)
    fireEvent.click(screen.getByRole('button', { name: 'Load older runs' }))
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(53))
    const asked = requestsTo('GET', RUNS_PATH).map((r) => new URL(r.url).searchParams.get('before'))
    expect(asked).toContain('run-49')
    expect(screen.queryByRole('button', { name: 'Load older runs' })).toBeNull()
  })

  it('drops loaded older pages when the newest page changes, so no run goes missing', async () => {
    let newest = manyRuns(100, 50).reverse()
    renderAt(RUNS, {
      [`GET ${RUNS_PATH}`]: (req) =>
        new URL(req.url).searchParams.get('before')
          ? json({ data: manyRuns(1, 50).reverse() })
          : json({ data: newest }),
    })
    const list = await runList()
    fireEvent.click(await screen.findByRole('button', { name: 'Load older runs' }))
    await waitFor(() => expect(within(list).getAllByRole('listitem')).toHaveLength(100))
    newest = [{ ...RUN_TEST, id: 'run-150' }, ...newest.slice(0, 49)]
    fireEvent.click(within(list).getAllByRole('button', { name: /Test run/ })[0]!)
    fireEvent.click(await screen.findByRole('button', { name: 'All runs' }))
    const refreshed = await runList()
    await waitFor(() => expect(within(refreshed).getAllByRole('listitem')).toHaveLength(50))
    expect(screen.getByRole('button', { name: 'Load older runs' })).toBeInTheDocument()
  })

  describe('while a run is open', () => {
    afterEach(() => vi.useRealTimers())

    it('refreshes the list until every run has finished', async () => {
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
      expect(asked()).toBe(settled)
    })
  })
})
