import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SEMANTIC_SOURCE_COLUMNS } from './columns'
import type { SemanticSource } from './types'

const SYNCED = {
  id: 's1',
  name: 'Finance',
  enabled: true,
  last_sync_at: '2026-11-01T08:00:00Z',
  last_sync_status: 'ok',
} as unknown as SemanticSource

function cellText(id: string, row: SemanticSource): string {
  const column = SEMANTIC_SOURCE_COLUMNS.find((c) => c.id === id)!
  return render(<>{column.cell(row, new Set())}</>).container.textContent ?? ''
}

describe('semantic source columns', () => {
  it('shows only the time of a synced source', () => {
    const text = cellText('last_sync', SYNCED)
    expect(text).not.toContain('Synced')
    expect(text).toMatch(/2026|ago/)
  })

  it('keeps the mark on a failed sync', () => {
    expect(cellText('last_sync', { ...SYNCED, last_sync_status: 'error' })).toContain('Failed')
  })

  it('marks a disabled source and leaves an enabled one blank', () => {
    expect(cellText('enabled', SYNCED)).toBe('')
    expect(cellText('enabled', { ...SYNCED, enabled: false })).toBe('Disabled')
  })
})
