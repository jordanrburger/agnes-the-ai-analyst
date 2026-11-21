import { describe, expect, it } from 'vitest'
import { sourceLine } from './PersonFacts'

describe('where a person’s directory fields come from', () => {
  it('names one source once when every field shares it', () => {
    expect(sourceLine({ unit: 'hr', title: 'hr', manager_email: 'hr' })).toBe('From the hr import')
  })

  it('groups the fields by source when they differ', () => {
    expect(sourceLine({ unit: 'hr', title: 'hr', manager_email: 'admin', name: 'account' })).toBe(
      'Unit and title from the hr import; manager from an admin edit',
    )
  })

  it('says nothing when no field has a source', () => {
    expect(sourceLine({})).toBeUndefined()
  })
})
