import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { STAGE_COLUMNS } from './loop-columns'
import type { Stage } from './types'

function statusText(status: string): string {
  const row = {
    kind: 'judge',
    recent: [{ status, created_at: null }],
    counts: {},
  } as unknown as Stage
  const column = STAGE_COLUMNS.find((c) => c.id === 'status')!
  return render(<>{column.cell(row, new Set())}</>).container.textContent ?? ''
}

describe('improvement loop stage status', () => {
  it('leaves a finished job blank and marks a failed or running one', () => {
    expect(statusText('done')).toBe('')
    expect(statusText('failed')).toBe('Failed')
    expect(statusText('running')).toBe('Running')
  })
})
