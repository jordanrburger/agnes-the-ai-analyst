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
      actions: [
        ...base.actions,
        { role: 'field' as const, kind: 'search', name: 'Search digests' },
      ],
    }
    expect(diffStructure(base, withSearch)).toEqual([
      'action missing in React: field[search] "Search digests"',
    ])
  })
  it('tells a search box from a checkbox of the same name', () => {
    const control = (kind: string) => ({
      ...base,
      actions: [{ role: 'field' as const, kind, name: 'Filter' }],
    })
    expect(diffStructure(control('checkbox'), control('search'))).toEqual([
      'action missing in React: field[search] "Filter"',
      'action extra in React: field[checkbox] "Filter"',
    ])
  })
  it('tells a disabled control from a usable one', () => {
    const button = (disabled: boolean) => ({
      ...base,
      actions: [{ role: 'button' as const, name: 'Save', ...(disabled ? { disabled } : {}) }],
    })
    expect(diffStructure(button(true), button(false))).toEqual([
      'action missing in React: button "Save"',
      'action extra in React: button "Save" (disabled)',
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
