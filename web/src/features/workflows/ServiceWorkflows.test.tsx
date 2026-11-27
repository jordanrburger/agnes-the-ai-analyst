import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { builtInJobColumns } from './ServiceWorkflows'
import type { BuiltInJob } from './types'

const JOB: BuiltInJob = {
  area: 'Data',
  label: 'Nightly sync job',
  name: 'sync',
  schedule: 'every 1h',
  last_run_at: '2026-11-24T07:00:00Z',
  last_result: { at: '2026-11-24T07:00:00Z', state: 'ok', source: 'scheduler' },
  last_failure: {
    at: '2026-11-23T07:00:00Z',
    state: 'failed',
    source: 'scheduler',
    error: 'connection reset by peer',
  },
}

describe('built-in job columns', () => {
  it('has no Last failure column and keeps the failure in the Last run tooltip', () => {
    const columns = builtInJobColumns()
    expect(columns.map((c) => c.header)).toEqual(['Job', 'Schedule', 'Last run'])
    const { container } = render(<>{columns[2]!.cell(JOB, new Set())}</>)
    expect(container.textContent).not.toContain('connection reset by peer')
    expect(container.querySelector('[title]')?.getAttribute('title')).toMatch(
      /^Last failure .+: connection reset by peer$/,
    )
  })

  it('says a failed last run with its mark', () => {
    const failed = { ...JOB, last_result: { ...JOB.last_result!, state: 'failed' as const } }
    const { container } = render(<>{builtInJobColumns()[2]!.cell(failed, new Set())}</>)
    expect(container.textContent).toContain('Failed')
  })
})
