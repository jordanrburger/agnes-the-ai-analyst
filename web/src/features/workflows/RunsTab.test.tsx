import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RUN_LIVE, RUN_TEST, RUN_TEST_DETAIL, WF_ID } from './testing/fixtures'
import { bodyOf, json, renderAt, requestsTo, stubFetch } from './testing/harness'

vi.mock('../../patterns/ProseBlocks', () => ({
  DiagramFigure: ({ source }: { source: string }) => <pre>{source}</pre>,
}))

stubFetch()

const RUNS = `/workflows/${WF_ID}?tab=runs`
const EDITOR = { id: 'u-editor', email: 'editor@example.com' }

describe('Workflow runs', () => {
  it('labels live and test runs and opens one to show how a test run went', async () => {
    renderAt(RUNS)
    expect(await screen.findByText('Live run')).toBeInTheDocument()
    expect(screen.getByText('Test run')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Test run/ }))
    expect(await screen.findByText('Did not run')).toBeInTheDocument()
    expect(screen.getByText('escalate')).toBeInTheDocument()
    expect(screen.getByText('Writes only pretended')).toBeInTheDocument()
    expect(requestsTo('GET', `/api/workflow-runs/${RUN_TEST.id}`)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /notify/ }))
    expect(await screen.findByText('Simulated receipt')).toBeInTheDocument()
    expect(screen.getByText(/Nothing was sent for slack.post_message/)).toBeInTheDocument()
  })

  it('shows the attempts and receipts of a live step and cancels an open run after confirming', async () => {
    let cancelled = false
    renderAt(RUNS, {
      'POST /api/workflow-runs/run-live/cancel': () => {
        cancelled = true
        return json({ run_id: 'run-live', state: 'cancelling', already_finished: false })
      },
    })
    fireEvent.click(await screen.findByRole('button', { name: /Live run/ }))
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    expect(await screen.findByText(/1: Accepted/)).toBeInTheDocument()
    expect(screen.getByText(/Accepted, reference slack-123/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel run' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', '/api/workflow-runs/run-live/cancel')).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, cancel the run' }))
    await waitFor(() => expect(cancelled).toBe(true))
  })

  it('reopens the run named in the address and refreshes the list when going back', async () => {
    renderAt(`${RUNS}&run=${RUN_TEST.id}`)
    expect(await screen.findByText('Did not run')).toBeInTheDocument()
    const before = requestsTo('GET', `/api/workflows/${WF_ID}/runs`).length
    fireEvent.click(screen.getByRole('button', { name: 'All runs' }))
    expect(await screen.findByText('Live run')).toBeInTheDocument()
    await waitFor(() =>
      expect(requestsTo('GET', `/api/workflows/${WF_ID}/runs`).length).toBeGreaterThan(before),
    )
  })

  it('offers no Cancel for a run that has finished', async () => {
    renderAt(RUNS)
    fireEvent.click(await screen.findByRole('button', { name: /Test run/ }))
    await screen.findByText('Did not run')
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
    expect(await screen.findByText('Did not run')).toBeInTheDocument()
  })

  it('starts a test run from a step of a finished run, seeded with that run', async () => {
    renderAt(RUNS, {
      [`POST /api/workflows/${WF_ID}/test-runs`]: () => json({ ...RUN_TEST, created: true }, 201),
    })
    fireEvent.click(await screen.findByRole('button', { name: /Test run/ }))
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

  it('hides the start buttons from someone who is not the owner', async () => {
    renderAt(RUNS, {}, EDITOR)
    fireEvent.click(await screen.findByRole('button', { name: /Test run/ }))
    fireEvent.click(await screen.findByRole('button', { name: /notify/ }))
    expect(await screen.findByText('Simulated receipt')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Run from this step' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'All runs' }))
    expect(await screen.findByText('Live run')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Start test run' })).toBeNull()
  })

  it('tells a reader why the runs are hidden', async () => {
    renderAt(
      RUNS,
      {
        [`GET /api/workflows/${WF_ID}/runs`]: () =>
          json({ detail: { error: 'insufficient_level', message: 'no' } }, 403),
      },
      EDITOR,
    )
    expect(await screen.findByText(/Only an Editor of this workflow/)).toBeInTheDocument()
  })

  it('does not open a run of another workflow under this workflow', async () => {
    renderAt(`${RUNS}&run=run-foreign`, {
      'GET /api/workflow-runs/run-foreign': () =>
        json({
          ...RUN_TEST_DETAIL,
          run: { ...RUN_TEST, id: 'run-foreign', artifact_id: 'wf-other', state: 'running' },
        }),
    })
    expect(await screen.findByText('That run belongs to another workflow')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel run' })).toBeNull()
    expect(await screen.findByText('Live run')).toBeInTheDocument()
  })

  describe('while a run is open', () => {
    afterEach(() => vi.useRealTimers())

    it('refreshes the list until every run has finished', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      let open = true
      renderAt(RUNS, {
        [`GET /api/workflows/${WF_ID}/runs`]: () =>
          json({ data: [open ? RUN_LIVE : { ...RUN_LIVE, state: 'succeeded' }] }),
      })
      expect(await screen.findByText('Running')).toBeInTheDocument()
      const asked = () => requestsTo('GET', `/api/workflows/${WF_ID}/runs`).length
      const first = asked()
      open = false
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_500)
      })
      await waitFor(() => expect(asked()).toBeGreaterThan(first))
      expect(await screen.findByText('Finished')).toBeInTheDocument()
      const settled = asked()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000)
      })
      expect(asked()).toBe(settled)
    })
  })
})
