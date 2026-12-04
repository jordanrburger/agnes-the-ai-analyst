import { describe, expect, it } from 'vitest'
import { chartScope, effectiveHighlights, listScope, peopleTabHref } from './peopleScope'

const mine = { path: 'Sales / EMEA', pending: false }
const nobody = { path: undefined, pending: false }

describe('what Who and Light up ask the chart for', () => {
  it('lights up my unit with nothing lit, and narrows the lit highlights to it', () => {
    expect(chartScope({ who: 'mine' }, { isAdmin: false, mine, coloured: [] })).toEqual({
      groups: ['my_unit'],
    })
    expect(
      chartScope({ who: 'mine', hl: 'leads' }, { isAdmin: false, mine, coloured: [] }),
    ).toEqual({ groups: ['leads'], unit: 'Sales / EMEA' })
    expect(
      chartScope({ who: 'mine', hl: 'leads' }, { isAdmin: false, mine: nobody, coloured: [] }),
    ).toEqual({ groups: ['my_unit'] })
  })

  it('narrows a chosen unit, and maps the highlight names to the lenses of the API', () => {
    expect(
      chartScope(
        { who: 'unit', unit: 'Sales', hl: 'questions,away' },
        { isAdmin: false, mine, coloured: [] },
      ),
    ).toEqual({ groups: ['operations', 'away'], unit: 'Sales' })
    expect(chartScope({ hl: 'gaps' }, { isAdmin: false, mine, coloured: [] }).groups).toEqual([
      'coverage',
    ])
  })

  it('opens the paths to every coloured group, and keeps the other lit ones without any', () => {
    expect(chartScope({ hl: 'groups' }, { isAdmin: false, mine, coloured: ['g1', 'g2'] })).toEqual({
      groups: ['access_group'],
      accessGroups: ['g1', 'g2'],
    })
    expect(chartScope({ hl: 'groups' }, { isAdmin: false, mine, coloured: [] })).toEqual({
      groups: [],
    })
    expect(
      chartScope({ hl: 'leads,groups' }, { isAdmin: false, mine, coloured: [] }).groups,
    ).toEqual(['leads'])
  })

  it('keeps Needs fixing for admins', () => {
    expect(effectiveHighlights({ hl: 'leads,fixing' }, false)).toEqual(['leads'])
    expect(chartScope({ hl: 'fixing' }, { isAdmin: true, mine, coloured: [] }).groups).toEqual([
      'needs_fixing',
    ])
  })
})

describe('what Who and Light up ask the list for', () => {
  it('asks for the views of the lit highlights, narrowed to the unit', () => {
    expect(listScope({ who: 'mine' }, { isAdmin: false, mine })).toEqual({
      views: ['my_unit'],
      clients: [],
    })
    expect(listScope({ who: 'mine', hl: 'leads,away' }, { isAdmin: false, mine })).toEqual({
      views: ['leads', 'away'],
      clients: [],
      unit: 'Sales / EMEA',
    })
  })

  it('builds the rows of Groups and Needs fixing on the page, beside the server views', () => {
    expect(listScope({ hl: 'leads,groups' }, { isAdmin: false, mine })).toEqual({
      views: ['leads'],
      clients: ['groups'],
    })
    expect(listScope({ hl: 'fixing' }, { isAdmin: true, mine }).clients).toEqual(['fixing'])
    expect(listScope({ hl: 'fixing' }, { isAdmin: false, mine }).clients).toEqual([])
  })
})

describe('where the People tabs lead', () => {
  const params = (href: string) => new URLSearchParams(href.split('?')[1])

  it('opens a saved Whole tree branch from its start, without the person Team was showing', () => {
    const fromTeam = {
      from: 'lead@example.com',
      focus: 'other@example.com',
      shape: 'team' as const,
    }
    const tree = params(peopleTabHref(fromTeam, 'tree', false, false))
    expect(tree.get('from')).toBe('lead@example.com')
    expect(tree.get('focus')).toBeNull()
    expect(tree.get('shape')).toBe('tree')
    const team = params(peopleTabHref({ focus: 'other@example.com' }, 'tree', false, false))
    expect(team.get('focus')).toBe('other@example.com')
  })
})
