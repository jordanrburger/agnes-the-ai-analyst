import { describe, expect, it } from 'vitest'
import { HOSTED, LINKED, NOT_SERVICE_APP, SERVICE_APP, inView, validateAppsSearch } from './state'
import type { DataAppRow } from './types'

const app = (patch: Partial<DataAppRow>) =>
  ({ owner_user_id: 'someone', my_role: null, visible_as_admin: false, ...patch }) as DataAppRow

describe('validateAppsSearch', () => {
  it('turns the old kind tabs into filters', () => {
    expect(validateAppsSearch({ view: 'hosted' })).toEqual({ hosting: HOSTED })
    expect(validateAppsSearch({ view: 'linked' })).toEqual({ hosting: LINKED })
    expect(validateAppsSearch({ view: 'service' })).toEqual({ type: SERVICE_APP })
  })

  it('keeps a filter already in the link over the old tab', () => {
    expect(validateAppsSearch({ view: 'hosted', hosting: LINKED })).toEqual({ hosting: LINKED })
    expect(validateAppsSearch({ view: 'service', type: NOT_SERVICE_APP })).toEqual({
      type: SERVICE_APP,
    })
  })

  it('keeps the place tabs', () => {
    expect(validateAppsSearch({ view: 'mine' })).toEqual({ view: 'mine' })
    expect(validateAppsSearch({ view: 'instance' })).toEqual({ view: 'instance' })
  })
})

describe('inView', () => {
  const adminOnly = app({ visible_as_admin: true })
  const shared = app({ sent_to_me: true })
  const everyone = app({})
  const mine = app({ owner_user_id: 'me' })

  it('leaves apps an admin sees only as admin out of All', () => {
    expect(inView('all', adminOnly, 'me')).toBe(false)
    expect(inView('all', shared, 'me')).toBe(true)
    expect(inView('all', mine, 'me')).toBe(true)
  })

  it('lists every app under All on instance', () => {
    expect(inView('instance', adminOnly, 'me')).toBe(true)
    expect(inView('instance', shared, 'me')).toBe(true)
  })

  it('splits Mine from Shared with me', () => {
    expect(inView('mine', mine, 'me')).toBe(true)
    expect(inView('shared', mine, 'me')).toBe(false)
    expect(inView('shared', shared, 'me')).toBe(true)
    expect(inView('shared', adminOnly, 'me')).toBe(false)
    expect(inView('shared', everyone, 'me')).toBe(false)
  })
})
