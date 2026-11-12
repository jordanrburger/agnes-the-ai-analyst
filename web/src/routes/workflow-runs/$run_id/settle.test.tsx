import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RUN_LIVE_DETAIL } from '../../../features/workflows/testing/fixtures'
import {
  bodyOf,
  json,
  renderAt,
  requestsTo,
  stubFetch,
} from '../../../features/workflows/testing/harness'

vi.mock('../../../patterns/ProseBlocks', () => ({
  DiagramFigure: ({ source }: { source: string }) => <pre>{source}</pre>,
}))

stubFetch()

const PAGE = '/workflow-runs/run-live/settle'
const POST = '/api/workflow-runs/run-live/invocations/inv-1/reconcile'

const reduced = {
  reduced: true,
  run: RUN_LIVE_DETAIL.run,
  runs: [],
  steps: [],
  paths: {},
  invocations: [
    {
      id: 'inv-1',
      run_id: 'run-live',
      contract_name: 'slack.post_message',
      effect: 'write',
      state: 'outcome_unknown',
      attempts: [],
      receipts: [{ id: 'rec-1', state: 'unknown', provider_ref: null }],
      can_reconcile: true,
    },
  ],
}

describe('Settle an action', () => {
  it('shows only the waiting action without the workflow page and settles it after confirming', async () => {
    renderAt(PAGE, {
      'GET /api/workflow-runs/run-live': () => json(reduced),
      [`POST ${POST}`]: () =>
        json({
          run_id: 'run-live',
          invocation_id: 'inv-1',
          state: 'succeeded',
          receipt_state: 'reconciled_accepted',
          already_decided: false,
        }),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Carry on, it was sent' }))
    const dialog = await screen.findByRole('dialog')
    expect(requestsTo('POST', POST)).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Yes, it was sent' }))
    await waitFor(() => expect(requestsTo('POST', POST)).toHaveLength(1))
    expect(await bodyOf('POST', POST)).toEqual({ outcome: 'accepted' })
    expect(requestsTo('GET', '/api/workflows/wf-1')).toHaveLength(0)
  })

  it('says nothing is left when the server finds nothing to settle', async () => {
    renderAt(PAGE, {
      'GET /api/workflow-runs/run-live': () =>
        json({ detail: { error: 'nothing_to_settle', message: 'x' } }, 403),
    })
    expect(await screen.findByText('Nothing here needs your answer any more.')).toBeInTheDocument()
  })
})
