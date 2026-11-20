import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_VIEW_STORAGE_KEY,
  agentsShown,
  chartGroupHref,
  isLegacyPeopleSearch,
  parsePeopleSearch,
  peopleCanonicalHref,
  peopleHref,
  agentPanelHref,
  unitPanelHref,
  personPanelHref,
  readStoredView,
  resolvePeopleView,
  writeStoredView,
} from './peopleView'

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
})

describe('the People view', () => {
  it('opens on the chart unless a view was remembered, and a phone always opens the list', () => {
    expect(resolvePeopleView({}, undefined, false)).toBe('chart')
    expect(resolvePeopleView({}, 'list', false)).toBe('list')
    expect(resolvePeopleView({}, 'chart', false)).toBe('chart')
    expect(resolvePeopleView({}, 'chart', true)).toBe('list')
    expect(resolvePeopleView({ view: 'chart' }, 'list', true)).toBe('chart')
  })

  it('keeps the person, the unit and the view group when the tab changes', () => {
    const search = parsePeopleSearch({
      view: 'chart',
      q: 'ana',
      person: 'ana@x.test',
      unit: 'Sales',
      group: 'leads',
    })
    const href = peopleHref(search, 'list')
    expect(href).toContain('view=list')
    expect(href).not.toContain('q=ana')
    expect(href).toContain('person=ana%40x.test')
    expect(href).toContain('unit=Sales')
    expect(href).toContain('group=leads')
  })

  it('shows agents unless the address turns them off', () => {
    expect(agentsShown(parsePeopleSearch({ view: 'chart' }))).toBe(true)
    const off = parsePeopleSearch({ view: 'chart', agents: '0' })
    expect(agentsShown(off)).toBe(false)
    expect(peopleHref(off, 'chart')).toContain('agents=0')
  })

  it('reads the needs fixing view', () => {
    expect(parsePeopleSearch({ view: 'chart', group: 'needs_fixing' }).group).toBe('needs_fixing')
  })

  it('opens a person panel from the address', () => {
    const href = personPanelHref({ unit: 'Sales' }, 'chart', 'ana@x.test')
    expect(href).toBe('/people?view=chart&unit=Sales&person=ana%40x.test')
    expect(personPanelHref({ person: 'ana@x.test' }, 'list', undefined)).toBe('/people?view=list')
  })

  it('opens one panel at a time, a person or an agent', () => {
    expect(parsePeopleSearch({ view: 'chart', agent: 'ag1' }).agent).toBe('ag1')
    const withPerson = { view: 'chart' as const, person: 'a@x.test' }
    expect(agentPanelHref(withPerson, 'chart', 'ag1')).toBe('/people?view=chart&agent=ag1')
    expect(personPanelHref({ view: 'chart', agent: 'ag1' }, 'chart', 'a@x.test')).toBe(
      '/people?view=chart&person=a%40x.test',
    )
    expect(agentPanelHref({ view: 'chart', agent: 'ag1' }, 'chart', undefined)).toBe(
      '/people?view=chart',
    )
  })

  it('opens the unit panel instead of a person or an agent and reads the new views', () => {
    expect(parsePeopleSearch({ view: 'chart', unit_panel: 'Finance / Treasury' }).unit_panel).toBe(
      'Finance / Treasury',
    )
    const open = { view: 'chart' as const, person: 'a@x.test', agent: 'ag1' }
    expect(unitPanelHref(open, 'chart', 'Finance')).toBe('/people?view=chart&unit_panel=Finance')
    expect(personPanelHref({ view: 'chart', unit_panel: 'Finance' }, 'chart', 'a@x.test')).toBe(
      '/people?view=chart&person=a%40x.test',
    )
    expect(parsePeopleSearch({ view: 'chart', group: 'operations' }).group).toBe('operations')
    expect(parsePeopleSearch({ view: 'list', group: 'coverage' }).group).toBe('coverage')
  })

  it('remembers the last view and survives storage that throws', () => {
    expect(readStoredView()).toBeUndefined()
    writeStoredView('chart')
    expect(localStorage.getItem(PEOPLE_VIEW_STORAGE_KEY)).toBe('chart')
    expect(readStoredView()).toBe('chart')
    localStorage.setItem(PEOPLE_VIEW_STORAGE_KEY, 'units')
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
  const to = (raw: Record<string, unknown>, stored?: 'chart' | 'list') =>
    peopleCanonicalHref(raw, stored, false)

  it('send /people?focus= and ?from= to the chart', () => {
    expect(to({ focus: 'ana@x.test' })).toBe('/people?view=chart&focus=ana%40x.test')
    expect(to({ from: 'ana@x.test' }, 'list')).toContain('view=chart')
  })

  it('send the Units tab to the list with its unit', () => {
    expect(to({ view: 'units', unit: 'Sales', find: 'data' })).toBe('/people?view=list&unit=Sales')
    expect(to({ view: 'units', unit: NOT_IN_DIRECTORY_PARAM })).toBe(
      '/people?view=list&unit=%21outside',
    )
    expect(to({ view: 'units' })).toBe('/people?view=list')
  })

  it('send the focus view to the chart and ?layout=list to the list', () => {
    expect(to({ view: 'chart', layout: 'focus', focus: 'a@x.test' })).toBe(
      '/people?view=chart&focus=a%40x.test',
    )
    expect(to({ layout: 'list' })).toBe('/people?view=list')
    expect(to({ layout: 'list', focus: 'ana@x.test' })).toBe(
      '/people?view=chart&focus=ana%40x.test',
    )
  })

  it('send the focus layout to the chart even without a view', () => {
    expect(to({ layout: 'focus', focus: 'a@x.test' }, 'list')).toBe(
      '/people?view=chart&focus=a%40x.test',
    )
    expect(to({ layout: 'focus' }, 'list')).toBe('/people?view=chart')
  })

  it('drop what one view cannot show: needs fixing on the list, people outside the directory on the chart', () => {
    expect(isLegacyPeopleSearch({ view: 'list', group: 'needs_fixing' })).toBe(true)
    expect(to({ view: 'list', group: 'needs_fixing' })).toBe('/people?view=list')
    expect(isLegacyPeopleSearch({ view: 'chart', unit: NOT_IN_DIRECTORY_PARAM })).toBe(true)
    expect(to({ view: 'chart', unit: NOT_IN_DIRECTORY_PARAM })).toBe('/people?view=chart')
    expect(isLegacyPeopleSearch({ view: 'chart', group: 'needs_fixing' })).toBe(false)
  })

  it('drop a group the views do not have, so a hand-made link opens Everyone', () => {
    expect(isLegacyPeopleSearch({ view: 'chart', group: 'everyone' })).toBe(true)
    expect(to({ view: 'chart', group: 'everyone' })).toBe('/people?view=chart')
    expect(to({ view: 'list', group: 'nobody', q: 'ana' })).toBe('/people?view=list&q=ana')
    expect(isLegacyPeopleSearch({ view: 'chart', group: 'leads' })).toBe(false)
  })

  it('turn the old list views into a group of the list', () => {
    expect(to({ view: 'my_unit', q: 'a' })).toBe('/people?view=list&q=a&group=my_unit')
    expect(to({ view: 'everyone' })).toBe('/people?view=list')
  })

  it('drop the old agents flags, since agents show by default', () => {
    expect(to({ show: 'agents', focus: 'a@x.test' })).not.toContain('agents')
    expect(to({ view: 'chart', agents: 'true' })).toBe('/people?view=chart')
  })

  it('leave a current URL alone and send a bare /people to the remembered view', () => {
    expect(isLegacyPeopleSearch({ view: 'list', unit: 'Sales' })).toBe(false)
    expect(isLegacyPeopleSearch({ view: 'units' })).toBe(true)
    expect(isLegacyPeopleSearch({ q: 'ana' })).toBe(true)
    expect(to({ q: 'ana' }, 'chart')).toBe('/people?view=chart&q=ana')
    expect(to({})).toBe('/people?view=chart&group=my_unit')
    expect(to({}, 'list')).toBe('/people?view=list&group=my_unit')
    expect(to({ view: 'chart' })).toBe('/people?view=chart')
  })
})

describe('the Group view address', () => {
  it('reads a lone access_group as the Group view', () => {
    expect(parsePeopleSearch({ access_group: 'g1' })).toEqual({
      group: 'access_group',
      access_group: 'g1',
    })
    expect(isLegacyPeopleSearch({ view: 'chart', access_group: 'g1' })).toBe(true)
    expect(isLegacyPeopleSearch({ view: 'chart', group: 'access_group', access_group: 'g1' })).toBe(
      false,
    )
    expect(isLegacyPeopleSearch({ view: 'list', group: 'access_group' })).toBe(true)
  })

  it('keeps the group only on the chart and only for the Group view', () => {
    expect(peopleHref({ group: 'access_group', access_group: 'g1' }, 'chart')).toContain(
      'access_group=g1',
    )
    const list = peopleHref({ group: 'access_group', access_group: 'g1' }, 'list')
    expect(list).not.toContain('access_group')
    expect(peopleHref({ group: 'leads', access_group: 'g1' }, 'chart')).not.toContain(
      'access_group',
    )
  })

  it('builds the chart link for one group', () => {
    expect(chartGroupHref('g 1')).toBe('/people?view=chart&group=access_group&access_group=g+1')
  })
})
