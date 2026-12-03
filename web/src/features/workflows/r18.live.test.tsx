import { act, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { frameHeight, LANE_CONTROLS_FRAME, type FlowLayout } from '../../patterns/flowLayout'
import { RunStatus, runMenu } from './RunStrip'
import { QUEUED_LINE, rawError, runFailure, stepMark } from './runs'
import { RUN_LIVE, RUN_LIVE_DETAIL, WF_ID } from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'
import type { WorkflowRun } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: () => <div data-testid="diagram" />,
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`

describe('round 18 header', () => {
  it('keeps Activate primary and never swaps buttons while the shown run loads', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    renderAt(`${PAGE}?tab=runs&run=run-live`, {
      [`GET /api/workflow-runs/${RUN_LIVE.id}`]: async () => {
        await gate
        return json(RUN_LIVE_DETAIL)
      },
    })
    const activate = await screen.findByRole('button', { name: /^Activate version/ })
    const before = activate.textContent
    expect(screen.getByRole('button', { name: 'Stop run' })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await act(async () => {
      release()
      await gate
    })
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Stop run' })).not.toHaveAttribute(
        'aria-disabled',
        'true',
      ),
    )
    const after = screen.getByRole('button', { name: /^Activate version/ })
    expect(after.textContent).toBe(before)
    expect(screen.getByRole('button', { name: 'Run now' })).toBeInTheDocument()
  })
})

describe('round 18 lane canvas', () => {
  it('is tall enough for the zoom column and the minimap with two lanes', () => {
    const layout = { width: 4000, height: 120, lanes: [{}, {}] } as unknown as FlowLayout
    expect(frameHeight(layout, 1100, false, true)).toBeGreaterThanOrEqual(LANE_CONTROLS_FRAME)
  })
})

describe('round 18 failed run note', () => {
  const RAW =
    'Long failed. schema_validation_failed: {"code": "schema_validation_failed", "message": "answer is not valid JSON", "session_id": "abc", "usage": {"in": 5}, "raw_answer": "<invoke>"}'
  it('words a schema failure in one sentence and keeps the details apart', () => {
    const found = rawError(RAW, 'schema_validation_failed', 'Long')
    expect(found?.summary).toBe("Long's answer was not in the expected format.")
    expect(found?.details).toContain('answer is not valid JSON')
    expect(found?.details).not.toContain('session_id')
  })
  it('puts any long or JSON error behind details', () => {
    expect(rawError('x'.repeat(201), null, 'Step')?.summary).toMatch(/failed/)
    expect(rawError('{"a": 1}', null, null)?.details).toBe('{"a": 1}')
    expect(rawError('Short and plain.', null, 'Step')).toBeNull()
  })
  it('keeps the raw text out of the run banner', () => {
    const detail = {
      ...RUN_LIVE_DETAIL,
      run: { ...RUN_LIVE, state: 'failed', error: RAW, error_code: 'schema_validation_failed' },
      steps: [
        {
          ...RUN_LIVE_DETAIL.steps[0],
          state: 'failed',
          decision: { error: RAW, error_code: 'schema_validation_failed' },
        },
      ],
    }
    const failure = runFailure(detail as never)
    expect(failure.reason).not.toContain('{')
    expect(failure.reason).toContain('expected format')
    expect(failure.details).toContain('answer is not valid JSON')
  })
})

describe('round 18 run picker', () => {
  it('pins runs that need you above the newest and fills up to ten', () => {
    const runs = Array.from({ length: 14 }, (_, index) => {
      const at = `2026-12-01T10:${String(10 + index).padStart(2, '0')}:00Z`
      return { ...RUN_LIVE, id: `r${index}`, created_at: at, started_at: at }
    }) as unknown as WorkflowRun[]
    const items = runMenu(
      { runs, runHref: (id) => `/r/${id}`, allRunsHref: '/all', waiting: new Set(['r0']) },
      'r1',
      new Date('2026-12-02T00:00:00Z'),
    )
    const hrefs = items.map((item) => ('href' in item ? item.href : ''))
    expect(hrefs[0]).toBe('/r/r0')
    expect(hrefs).toContain('/r/r1')
    expect(hrefs.length).toBe(11)
  })
})

describe('round 18 queued for a session', () => {
  const step = {
    ...RUN_LIVE_DETAIL.steps[0],
    state: 'running',
    decision: { detail: { cap_note: 'Waiting for a free agent session (the limit is 3)' } },
  }
  it('marks the step Queued', () => {
    expect(stepMark(step as never)).toEqual({ tone: 'running', label: 'Queued' })
  })
  it('reads Queued with one line in the run status', () => {
    render(
      <RunStatus
        run={{ ...RUN_LIVE, state: 'running' } as never}
        steps={[step] as never}
        onReadAsText={() => undefined}
      />,
    )
    expect(screen.getByText('Queued')).toBeInTheDocument()
    expect(screen.getByText(QUEUED_LINE)).toBeInTheDocument()
    expect(screen.queryByText('Running')).toBeNull()
  })
})
