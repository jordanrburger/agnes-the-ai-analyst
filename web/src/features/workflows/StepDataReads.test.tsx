import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StepDataReads } from './StepDataReads'
import { collectionNames, dataLimitsOf, dataReadsOf, limitsLine, readHeadline } from './dataReads'
import type { RunStep } from './types'

const NAMES = collectionNames({ bindings: { manuals: { collection: 'col_abc' } } })

function step(extra: Partial<RunStep>): RunStep {
  return {
    id: 's1',
    run_id: 'r1',
    step_path: 'find_part',
    branch: '',
    iteration: 0,
    state: 'succeeded',
    attempts: 0,
    max_attempts: 1,
    decision: null,
    output: null,
    started_at: null,
    finished_at: null,
    ...extra,
  }
}

const READS = [
  {
    kind: 'query',
    sql: 'SELECT part, stock FROM axentra_parts WHERE part = 42',
    sources: ['agnes_table:axentra_parts'],
    rows: 1200,
    truncated: true,
    outcome: 'ok',
    at: '2026-11-25T10:00:00Z',
  },
  {
    kind: 'search',
    collection: 'col_abc',
    query: 'part 42 torque',
    sources: ['collection:col_abc'],
    rows: 1,
    outcome: 'ok',
    at: '2026-11-25T10:00:01Z',
  },
  {
    kind: 'query',
    sql: 'SELECT * FROM salaries',
    sources: [],
    rows: 0,
    outcome: 'refused',
    error: 'the step may read only the tables it names',
    at: '2026-11-25T10:00:02Z',
  },
  { kind: 'mystery', rows: 3 },
]

describe('what the agent read in a step', () => {
  it('reads the entries defensively and words each one', () => {
    const reads = dataReadsOf(READS)
    expect(reads).toHaveLength(3)
    expect(reads.map((read) => readHeadline(read, NAMES))).toEqual([
      'Queried axentra_parts',
      'Searched Manuals for “part 42 torque”',
      'Query',
    ])
    expect(dataReadsOf('nope')).toEqual([])
    expect(dataLimitsOf({ queries: 20, rows: 5000, queries_used: 3 })).toBeNull()
    expect(
      limitsLine(dataLimitsOf({ queries: 20, rows: 5000, queries_used: 3, rows_used: 1201 })!),
    ).toBe('3 of 20 queries · 1,201 of 5,000 rows')
  })

  it('lists the queries with their SQL, marks a refused one and ends with the limits', () => {
    render(
      <StepDataReads
        step={step({
          data_reads: READS,
          data_limits: { queries: 20, rows: 5000, queries_used: 3, rows_used: 1201 },
        })}
        title="Find the part"
        names={NAMES}
      />,
    )
    expect(screen.getByRole('heading', { name: 'Data the agent read' })).toBeInTheDocument()
    expect(
      screen.getByText('Queried axentra_parts · 1,200 rows, cut short at the limit'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('SELECT part, stock FROM axentra_parts WHERE part = 42'),
    ).toBeInTheDocument()
    expect(screen.getByText('Searched Manuals for “part 42 torque” · 1 result')).toBeInTheDocument()
    expect(screen.getByText('Query · refused')).toBeInTheDocument()
    expect(screen.getByText('The step may read only the tables it names.')).toBeInTheDocument()
    expect(screen.getByText('3 of 20 queries · 1,201 of 5,000 rows')).toBeInTheDocument()
  })

  it('renders nothing for a step that read no data', () => {
    const { container } = render(<StepDataReads step={step({})} title="Find" names={NAMES} />)
    expect(container).toBeEmptyDOMElement()
  })
})
