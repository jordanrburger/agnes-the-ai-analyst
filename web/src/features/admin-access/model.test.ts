import { describe, expect, it } from 'vitest'
import { resourceSearchText, withOwnerNames, type FamilySection, type ResourceRow } from './model'

describe('owner names on access rows', () => {
  it('keeps the owner email searchable after showing the name', () => {
    const row = { name: 'Sales', id: 's1', owner: 'dana@example.com' } as ResourceRow
    const sections = [{ key: 'data', name: 'Data', blurb: '', rows: [row] }] as FamilySection[]
    const named = withOwnerNames(sections, new Map([['dana@example.com', 'Dana Novak']]))[0]
      ?.rows[0]
    expect(named?.owner).toBe('Dana Novak')
    expect(resourceSearchText(named as ResourceRow)).toContain('dana@example.com')
  })
})
