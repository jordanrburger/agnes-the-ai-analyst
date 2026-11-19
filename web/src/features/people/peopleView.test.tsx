import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_VIEW_STORAGE_KEY,
  isLegacyPeopleSearch,
  parsePeopleSearch,
  peopleCanonicalHref,
  peopleHref,
  readStoredView,
  resolvePeopleView,
  writeStoredView,
} from './peopleView'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('the People view', () => {
  it('opens on the list unless a view was remembered', () => {
    expect(resolvePeopleView({}, undefined)).toBe('list')
    expect(resolvePeopleView({}, 'units')).toBe('units')
    expect(resolvePeopleView({ view: 'chart' }, 'units')).toBe('chart')
  })

  it('keeps the focus when the view changes and drops what the other view would misread', () => {
    const search = parsePeopleSearch({ view: 'chart', q: 'ana', focus: 'ana@x.test', agents: true })
    const href = peopleHref(search, 'list')
    expect(href).toContain('view=list')
    expect(href).not.toContain('q=ana')
    expect(href).toContain('focus=ana%40x.test')
    expect(href).toContain('agents=true')
  })

  it('drops the unit filter text and the outside-the-directory pick on a switch', () => {
    const units = parsePeopleSearch({ view: 'units', find: 'data', unit: NOT_IN_DIRECTORY_PARAM })
    const list = peopleHref(units, 'list')
    expect(list).not.toContain('find=')
    expect(list).not.toContain('unit=')
    const kept = peopleHref(
      parsePeopleSearch({ view: 'units', find: 'data', unit: 'Sales' }),
      'units',
    )
    expect(kept).toContain('find=data')
    expect(kept).toContain('unit=Sales')
  })

  it('remembers the last view and survives storage that throws', () => {
    expect(readStoredView()).toBeUndefined()
    writeStoredView('units')
    expect(localStorage.getItem(PEOPLE_VIEW_STORAGE_KEY)).toBe('units')
    expect(readStoredView()).toBe('units')
    localStorage.setItem(PEOPLE_VIEW_STORAGE_KEY, 'nonsense')
    expect(readStoredView()).toBeUndefined()
    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('blocked')
      },
    })
    expect(readStoredView()).toBeUndefined()
    expect(() => writeStoredView('chart')).not.toThrow()
  })
})

describe('old People URLs', () => {
  const to = (raw: Record<string, unknown>, stored?: 'chart' | 'list' | 'units') =>
    peopleCanonicalHref(raw, stored)

  it('send /people?focus= and ?from= to the chart', () => {
    expect(to({ focus: 'ana@x.test' })).toBe('/people?view=chart&focus=ana%40x.test')
    expect(to({ from: 'ana@x.test' }, 'units')).toContain('view=chart')
  })

  it('send ?layout=list to the list, or to the focus view when it names a person', () => {
    expect(to({ layout: 'list' })).toBe('/people?view=list')
    expect(to({ layout: 'list', focus: 'ana@x.test' })).toBe(
      '/people?view=chart&focus=ana%40x.test&layout=focus',
    )
  })

  it('turn the old list views into a group of the list', () => {
    expect(to({ view: 'my_unit', q: 'a' })).toBe('/people?view=list&q=a&group=my_unit')
    expect(to({ view: 'everyone' })).toBe('/people?view=list')
  })

  it('turn ?show=agents into the one agents flag', () => {
    expect(to({ show: 'agents', focus: 'a@x.test' })).toContain('agents=true')
  })

  it('leave a current URL alone and send a bare /people to the remembered view', () => {
    expect(isLegacyPeopleSearch({ view: 'units', unit: 'Sales' })).toBe(false)
    expect(isLegacyPeopleSearch({ q: 'ana' })).toBe(true)
    expect(to({ q: 'ana' }, 'units')).toBe('/people?view=units&q=ana')
    expect(to({})).toBe('/people?view=list')
  })
})
