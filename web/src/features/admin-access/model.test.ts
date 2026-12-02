import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import { readableBatchRefusal } from './api'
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

describe('a refused grant batch', () => {
  it('says why each item was refused instead of the raw body', () => {
    const message = "A unit group follows the directory, so it can't hold memory domain curation."
    const detail = {
      error: 'grant_batch_refused',
      message: 'Nothing was changed: fix the listed items and send the batch again.',
      items: [{ index: 0, status: 409, error: 'unit_group_protected_right', message }],
    }
    const refused = readableBatchRefusal(new ApiError(JSON.stringify(detail), 422, [], detail))
    expect((refused as ApiError).message).toBe(message)
  })
})
