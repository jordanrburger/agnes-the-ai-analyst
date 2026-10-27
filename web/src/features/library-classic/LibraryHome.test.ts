import { describe, expect, it } from 'vitest'
import { entry } from '../library/fixtures'
import { ledger } from './LibraryHome'
import type { Entry } from './types'

const file = (id: string, overrides: Parameters<typeof entry>[1] = {}) =>
  entry(id, overrides) as unknown as Entry

const files = (entries: Entry[]) => ledger(entries).find((c) => c.view === 'files')

describe('ledger documents', () => {
  it('counts the files inside folders, not the folder rows', () => {
    const column = files([
      file('sharepoint', { is_folder: true, file_count: 412318 }),
      file('contracts', { is_folder: true, file_count: 40 }),
      file('report'),
    ])
    expect(column?.count).toBe(412359)
    expect(column?.noun).toBe('documents')
    expect(column?.rows).toBe(3)
  })

  it('leaves out the column when every folder is empty', () => {
    expect(files([file('empty', { is_folder: true, file_count: 0 })])).toBeUndefined()
  })

  it('reads one document in the singular', () => {
    expect(files([file('report')])?.noun).toBe('document')
  })
})
