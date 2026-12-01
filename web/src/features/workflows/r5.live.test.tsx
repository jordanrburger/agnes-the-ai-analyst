import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { narrowViewport } from '../../patterns/flowLayout'
import type { FlowLayout } from '../../patterns/flowLayout'
import { LastRun } from './columns'
import { plainRunError, runRowNote } from './runs'
import { runMenu, stopTitle } from './RunStrip'
import { decisionAnswer } from './taskAnswer'
import type { WorkflowListItem, WorkflowRun } from './types'

const NOW = new Date('2026-12-01T12:00:00')

function run(id: string, hour: number, extra: Partial<WorkflowRun> = {}): WorkflowRun {
  return {
    id,
    mode: 'test',
    state: 'succeeded',
    created_at: `2026-11-${String(hour).padStart(2, '0')}T09:00:00`,
    started_at: `2026-11-${String(hour).padStart(2, '0')}T09:00:00`,
    definition_version: 1,
    ...extra,
  } as WorkflowRun
}

describe('the run picker', () => {
  it('keeps the shown run and every waiting run beyond the newest ten', () => {
    const runs = Array.from({ length: 14 }, (_, i) => run(`r${i}`, i + 1))
    const items = runMenu(
      {
        runs,
        runHref: (id) => `?run=${id}`,
        allRunsHref: '?all=1',
        waiting: new Set(['r1']),
      },
      'r0',
      NOW,
    )
    const labels = items.map((item) => item.label)
    expect(items.length).toBe(10 + 2 + 1)
    expect(labels.some((label) => label.includes('shown now'))).toBe(true)
    expect(labels.some((label) => label.includes('Needs you'))).toBe(true)
    expect(labels.at(-1)).toBe('All runs')
  })
})

describe('the stop dialog title', () => {
  it('is in sentence case and adds the short id only for twins', () => {
    const one = run('wfr_aaaaaa11', 3)
    expect(stopTitle(one, NOW, [one])).toMatch(/^Stop the test run of .+\?$/)
    const twin = run('wfr_bbbbbb22', 3)
    expect(stopTitle(one, NOW, [one, twin])).toContain('(aaaaaa)')
  })
})

describe('a stopped run note', () => {
  it('keeps the server words and reads as a sentence', () => {
    expect(plainRunError('an agent step needs an output_schema to run')).toBe(
      'An agent step needs an output schema to run',
    )
  })
})

describe('a rejected run', () => {
  it('says Rejected on its row and its list card', () => {
    expect(runRowNote({ state: 'rejected' })).toBe('Rejected')
    render(
      <LastRun
        row={
          {
            active_version: 1,
            last_run: { status: 'rejected', finished_at: '2026-11-01T10:00:00Z' },
          } as unknown as WorkflowListItem
        }
      />,
    )
    expect(screen.getByText('Rejected')).toBeInTheDocument()
  })
})

describe('a person step answered with OK or Not OK', () => {
  it('answers with the words it shows', () => {
    const decision = { field: 'answer', kind: 'named', choices: [], note: undefined } as const
    expect(decisionAnswer(decision, true, '')).toEqual({ answer: 'OK' })
    expect(decisionAnswer(decision, false, 'No')).toEqual({ answer: 'Not OK: No' })
  })
})

describe('a narrow lane diagram', () => {
  it('starts the focused step right of the pinned lane names', () => {
    const layout = {
      width: 1600,
      height: 200,
      labelWidth: 176,
      lanes: [{ id: 'a', y: 0, height: 100 }],
      nodes: [{ id: 'first', x: 176, y: 0, width: 120, height: 40 }],
      edges: [],
    } as unknown as FlowLayout
    const view = narrowViewport(layout, 400, 'first')
    expect(view.x + 176 * view.zoom).toBeGreaterThanOrEqual(12)
  })
})
