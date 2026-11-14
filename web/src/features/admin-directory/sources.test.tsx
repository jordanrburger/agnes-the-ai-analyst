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
})
