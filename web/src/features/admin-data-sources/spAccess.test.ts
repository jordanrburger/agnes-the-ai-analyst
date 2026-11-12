import { describe, expect, it } from 'vitest'
import { permissionCheckRows, sharedWithText } from './spAccess'
import type { DataSource } from './types'

const source = (cell: Partial<NonNullable<DataSource['file_source']>>): DataSource => ({
  id: 's1',
  name: 'Team documents',
  source_type: 'sharepoint',
  derived: false,
  is_default: false,
  file_source: {
    certificate_status: 'ok',
    crawl_status: 'done',
    collections_no_group: 0,
    collections_total: 0,
    groups_matched: 0,
    group_names: [],
    document_permissions: false,
    extraction_ready: true,
    facts_extraction_ready: true,
    ...cell,
  },
})

describe('sharedWithText', () => {
  it('names the groups and warns when some folders reach nobody', () => {
    const shared = sharedWithText(
      source({
        collections_total: 3,
        groups_matched: 1,
        group_names: ['Finance'],
        collections_no_group: 2,
      }),
    )
    expect(shared.warn).toBe(true)
    expect(shared.text).toContain('Finance')
  })

  it('does not warn for a source with no scopes yet', () => {
    expect(sharedWithText(source({})).warn).toBe(false)
  })
})

describe('permissionCheckRows', () => {
  it('marks only a refused permission as a problem', () => {
    const rows = permissionCheckRows({
      connection_id: 'c',
      drive_id: 'd',
      checks: [
        { check: 'graph_content_read', ok: true, status: 200, detail: null },
        { check: 'graph_group_delta', ok: false, status: 403, detail: null },
        { check: 'graph_directory_read', ok: null, status: null, detail: 'no linked user' },
      ],
    })
    expect(rows.map((r) => [r.key, r.tone])).toEqual([
      ['graph_content_read', undefined],
      ['graph_group_delta', 'danger'],
      ['graph_directory_read', undefined],
    ])
  })
})
