import { describe, expect, it } from 'vitest'
import { diffStructure } from './structure'

describe('diffStructure', () => {
  const base = {
    records: ['Tables', '3 in this package'],
    actions: [
      { role: 'link' as const, name: 'Edit details…', href: '/admin/data-packages/p/edit' },
    ],
  }
  it('equal structures have no findings', () => expect(diffStructure(base, base)).toEqual([]))
  it('ignores order, not multiplicity', () => {
    expect(diffStructure({ ...base, records: ['3 in this package', 'Tables'] }, base)).toEqual([])
    expect(diffStructure({ ...base, records: ['Tables'] }, base)).toEqual([
      'record missing in React: "3 in this package"',
    ])
  })
  it('names a missing or extra action with its target', () => {
    expect(diffStructure({ ...base, actions: [] }, base)).toEqual([
      'action missing in React: link "Edit details…" → /admin/data-packages/p/edit',
    ])
  })
  it('names a missing form control', () => {
    const withSearch = {
      ...base,
      actions: [...base.actions, { role: 'field' as const, name: 'Search digests' }],
    }
    expect(diffStructure(base, withSearch)).toEqual([
      'action missing in React: field "Search digests"',
    ])
  })
  it('tells links apart by fragment', () => {
    const at = (href: string) => ({
      ...base,
      actions: [{ role: 'link' as const, name: 'Edit details…', href }],
    })
    expect(diffStructure(at('/admin/p#sharing'), at('/admin/p#tables'))).toEqual([
      'action missing in React: link "Edit details…" → /admin/p#tables',
      'action extra in React: link "Edit details…" → /admin/p#sharing',
    ])
  })
})
