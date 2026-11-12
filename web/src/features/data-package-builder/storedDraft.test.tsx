import { beforeEach, describe, expect, it } from 'vitest'
import { EMPTY_DRAFT } from './draft'
import {
  discardParkedPackage,
  parkPackageDraft,
  readParkedPackage,
  resumeParkedPackage,
} from './storedDraft'

beforeEach(() => window.localStorage.clear())

const draft = { ...EMPTY_DRAFT, name: 'Finance', slug: 'finance', tables: ['in.c-crm.deals'] }

describe('the package draft parked for the connect detour', () => {
  it('comes back with the tables registered on the trip already ticked', () => {
    parkPackageDraft({
      draft,
      knownTables: ['in.c-crm.deals', 'in.c-crm.accounts'],
      messages: [{ role: 'user', text: 'A finance package' }],
    })
    const parked = readParkedPackage()
    if (!parked) throw new Error('the parked draft did not come back')
    expect(parked.messages).toEqual([{ role: 'user', text: 'A finance package' }])
    const back = resumeParkedPackage(parked, [
      'in.c-crm.deals',
      'in.c-crm.accounts',
      'in.c-erp.invoices',
    ])
    expect(back.draft.name).toBe('Finance')
    expect(back.draft.tables).toEqual(['in.c-crm.deals', 'in.c-erp.invoices'])
    expect(back.added).toBe(1)
  })

  it('is gone once discarded, and ignores anything that is not a parked draft', () => {
    parkPackageDraft({ draft, knownTables: [], messages: [] })
    discardParkedPackage()
    expect(readParkedPackage()).toBeNull()
    window.localStorage.setItem('agnes_pkg_builder_draft_v1', '{"draft":{"name":"x"}}')
    expect(readParkedPackage()).toBeNull()
  })
})
