import { afterEach, describe, expect, it, vi } from 'vitest'
import { stringifySearch } from '../../searchParams'
import {
  toggleHighlight,
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_VIEW_STORAGE_KEY,
  agentsShown,
  chartGroupHref,
  groupIds,
  groupsParam,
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

  it('keeps the person, the unit and the highlight when the tab changes', () => {
    const search = parsePeopleSearch({
      view: 'chart',
      q: 'ana',
      person: 'ana@x.test',
      who: 'unit',
      unit: 'Sales',
      hl: 'leads',
    })
    const href = peopleHref(search, 'list')
    expect(href).toContain('view=list')
    expect(href).not.toContain('q=ana')
    expect(href).toContain('person=ana%40x.test')
    expect(href).toContain('who=unit')
    expect(href).toContain('unit=Sales')
    expect(href).toContain('hl=leads')
  })

  it('shows agents unless the address turns them off', () => {
    expect(agentsShown(parsePeopleSearch({ view: 'chart' }))).toBe(true)
    const off = parsePeopleSearch({ view: 'chart', agents: '0' })
    expect(agentsShown(off)).toBe(false)
    expect(peopleHref(off, 'chart')).toContain('agents=0')
  })

  it('reads the needs fixing view', () => {
    expect(parsePeopleSearch({ view: 'chart', hl: 'fixing' }).hl).toBe('fixing')
  })

  it('opens a person panel from the address', () => {
    const href = personPanelHref({ who: 'unit', unit: 'Sales' }, 'chart', 'ana@x.test')
    expect(href).toBe('/people?view=chart&who=unit&unit=Sales&person=ana%40x.test')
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
    expect(parsePeopleSearch({ view: 'chart', hl: 'questions' }).hl).toBe('questions')
    expect(parsePeopleSearch({ view: 'list', hl: 'gaps' }).hl).toBe('gaps')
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
    expect(to({ view: 'units', unit: 'Sales', find: 'data' })).toBe(
      '/people?view=list&who=unit&unit=Sales',
    )
    expect(to({ view: 'units', unit: NOT_IN_DIRECTORY_PARAM })).toBe(
      '/people?view=list&who=unit&unit=%21outside',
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

  it('drop people outside the directory on the chart and keep needs fixing on the list', () => {
    expect(isLegacyPeopleSearch({ view: 'chart', unit: NOT_IN_DIRECTORY_PARAM })).toBe(true)
    expect(to({ view: 'chart', unit: NOT_IN_DIRECTORY_PARAM })).toBe('/people?view=chart')
    expect(to({ view: 'list', group: 'needs_fixing' })).toBe('/people?view=list&hl=fixing')
    expect(isLegacyPeopleSearch({ view: 'chart', hl: 'fixing' })).toBe(false)
  })

  it('map the old group links onto Who and Highlight', () => {
    expect(to({ view: 'chart', group: 'my_unit' })).toBe('/people?view=chart&who=mine')
    expect(to({ view: 'chart', group: 'leads' })).toBe('/people?view=chart&hl=leads')
    expect(to({ view: 'chart', group: 'operations' })).toBe('/people?view=chart&hl=questions')
    expect(to({ view: 'list', group: 'coverage', q: 'ana' })).toBe(
      '/people?view=list&q=ana&hl=gaps',
    )
    expect(to({ view: 'chart', group: 'leads', unit: 'Sales' })).toBe(
      '/people?view=chart&who=unit&unit=Sales&hl=leads',
    )
    expect(to({ view: 'chart', group: 'everyone' })).toBe('/people?view=chart')
    expect(isLegacyPeopleSearch({ view: 'chart', group: 'leads' })).toBe(true)
    expect(isLegacyPeopleSearch({ view: 'chart', hl: 'leads' })).toBe(false)
  })

  it('turn the old list views into Who and Highlight', () => {
    expect(to({ view: 'my_unit', q: 'a' })).toBe('/people?view=list&q=a&who=mine')
    expect(to({ view: 'agents' })).toBe('/people?view=list&hl=agents')
    expect(to({ view: 'everyone' })).toBe('/people?view=list')
  })

  it('drop the old agents flags, since agents show by default', () => {
    expect(to({ show: 'agents', focus: 'a@x.test' })).not.toContain('agents')
    expect(to({ view: 'chart', agents: 'true' })).toBe('/people?view=chart')
  })

  it('leave a current URL alone and send a bare /people to the remembered view', () => {
    expect(isLegacyPeopleSearch({ view: 'list', who: 'unit', unit: 'Sales' })).toBe(false)
    expect(isLegacyPeopleSearch({ view: 'list', unit: 'Sales' })).toBe(true)
    expect(isLegacyPeopleSearch({ view: 'units' })).toBe(true)
    expect(isLegacyPeopleSearch({ q: 'ana' })).toBe(true)
    expect(to({ q: 'ana' }, 'chart')).toBe('/people?view=chart&q=ana')
    expect(to({})).toBe('/people?view=chart&who=mine')
    expect(to({}, 'list')).toBe('/people?view=list&who=mine')
    expect(to({ view: 'chart' })).toBe('/people?view=chart')
  })
})

describe('the Groups highlight address', () => {
  it('reads a lone access_group as the Groups highlight with that group', () => {
    expect(parsePeopleSearch({ access_group: 'g1' })).toEqual({ hl: 'groups', groups: 'g1' })
    expect(isLegacyPeopleSearch({ view: 'chart', access_group: 'g1' })).toBe(true)
    expect(isLegacyPeopleSearch({ view: 'chart', hl: 'groups', groups: 'g1' })).toBe(false)
    expect(to({ view: 'list', group: 'access_group', access_group: 'g1' })).toBe(
      '/people?view=list&hl=groups&groups=g1',
    )
  })

  const to = (raw: Record<string, unknown>) => peopleCanonicalHref(raw, undefined, false)

  it('keeps the coloured groups only while Groups is highlighted', () => {
    expect(peopleHref({ hl: 'groups', groups: 'g1,g2' }, 'list')).toContain('groups=g1%2Cg2')
    expect(peopleHref({ hl: 'leads', groups: 'g1' }, 'chart')).not.toContain('groups')
    expect(groupIds(groupsParam(['a,b', 'c']))).toEqual(['a,b', 'c'])
    expect(groupIds(groupsParam([]))).toEqual([])
    expect(groupIds(undefined)).toBeUndefined()
  })

  it('builds the chart link for one group', () => {
    expect(chartGroupHref('g 1')).toBe('/people?view=chart&hl=groups&groups=g%25201')
  })
})

describe('several lit highlights in the address', () => {
  it('reads them in one order and drops what it does not know', () => {
    expect(parsePeopleSearch({ view: 'chart', hl: 'away,leads' }).hl).toBe('leads,away')
    expect(parsePeopleSearch({ view: 'chart', hl: 'leads,bogus' }).hl).toBe('leads')
    expect(parsePeopleSearch({ view: 'chart', hl: 'bogus' }).hl).toBeUndefined()
    expect(isLegacyPeopleSearch({ view: 'chart', hl: 'away,leads' })).toBe(true)
    expect(isLegacyPeopleSearch({ view: 'chart', hl: 'leads,away' })).toBe(false)
  })

  it('keeps the address readable when the router writes the validated search back', () => {
    const written = stringifySearch(parsePeopleSearch({ view: 'chart', hl: 'away,leads' }))
    expect(written).toContain('hl=leads%2Caway')
    expect(written).not.toContain('%5B')
  })

  it('turns one on or off without touching the others, and leaves no empty hl', () => {
    const both = toggleHighlight({ hl: 'leads' }, 'away')
    expect(both.hl).toBe('leads,away')
    expect(peopleHref(both, 'chart')).toContain('hl=leads%2Caway')
    expect(peopleHref(toggleHighlight({ hl: 'leads' }, 'leads'), 'chart')).not.toContain('hl=')
    expect(toggleHighlight({ hl: 'groups,leads', groups: 'g1' }, 'groups')).toEqual({
      hl: 'leads',
    })
  })
})
