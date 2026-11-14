import { describe, expect, it } from 'vitest'
import type { DirectorySource } from './api'
import { directorySourceRows, sourceColumns, sourcesMeta } from './sources'

const source = (patch: Partial<DirectorySource>): DirectorySource => ({
  source: 'hr',
  generated_at: '2026-11-13T10:00:00Z',
  imported_at: '2026-11-13T10:00:00Z',
  imported_by: null,
  row_count: 4,
  matched_count: 4,
  unmatched_count: 0,
  kind: 'import',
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

describe('sources copy', () => {
  it('states the whole-person rule instead of a per-field merge between sources', () => {
    expect(sourcesMeta(false)).toContain('A source that names a person replaces all their fields')
    expect(sourcesMeta(true)).toContain('Job Description')
    expect(sourcesMeta(false)).not.toContain('higher source')
    const headers = sourceColumns().map((column) => column.header)
    expect(headers).toContain('Order')
    expect(headers).not.toContain('Precedence')
  })
})
