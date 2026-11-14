import { describe, expect, it } from 'vitest'
import type { DirectorySource } from './api'
import { directorySourceRows } from './sources'

const source = (patch: Partial<DirectorySource>): DirectorySource => ({
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 4,
  matched_count: 4,
  unmatched_count: 0,
  kind: 'import',
  version: 1,
  stale: false,
  ...patch,
})

describe('directorySourceRows', () => {
  it('lets an import be removed and remembers a rename', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'import-admin', renamed_from: 'admin' }),
        source({ kind: 'admin', source: 'admin' }),
      ],
      null,
    )
    const renamed = rows.find((row) => row.key === 'import-admin')
    expect(renamed).toMatchObject({ removable: true, people: 4, renamedFrom: 'admin' })
    expect(rows.find((row) => row.key === 'admin')?.removable).toBeUndefined()
  })

  it('orders imports by rank and carries the stale flag and the history entry', () => {
    const rows = directorySourceRows(
      [
        source({ source: 'lms', rank: 2, stale: true }),
        source({ source: 'hr', rank: 1, imported_at: '2026-11-01T10:00:00Z' }),
      ],
      null,
    )
    const imports = rows.filter((row) => row.history)
    expect(imports.map((row) => row.key)).toEqual(['hr', 'lms'])
    expect(imports.map((row) => row.stale)).toEqual([false, true])
  })
})
