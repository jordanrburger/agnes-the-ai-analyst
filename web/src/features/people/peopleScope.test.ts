import { describe, expect, it } from 'vitest'
import { chartScope, listScope } from './peopleScope'

const mine = { path: 'Sales / EMEA', pending: false }
const nobody = { path: undefined, pending: false }

describe('what Who and Highlight ask the chart for', () => {
  it('lights up my unit with no other highlight, and narrows another highlight to it', () => {
    expect(chartScope({ who: 'mine' }, { isAdmin: false, mine, coloured: [] })).toEqual({
      group: 'my_unit',
    })
    expect(
      chartScope({ who: 'mine', hl: 'leads' }, { isAdmin: false, mine, coloured: [] }),
    ).toEqual({
      group: 'leads',
      unit: 'Sales / EMEA',
    })
    expect(
      chartScope({ who: 'mine', hl: 'leads' }, { isAdmin: false, mine: nobody, coloured: [] }),
    ).toEqual({ group: 'my_unit' })
  })

  it('narrows a chosen unit, and maps the highlight names to the lenses of the API', () => {
    expect(
      chartScope(
        { who: 'unit', unit: 'Sales', hl: 'questions' },
        { isAdmin: false, mine, coloured: [] },
      ),
    ).toEqual({ group: 'operations', unit: 'Sales', accessGroups: undefined })
    expect(chartScope({ hl: 'gaps' }, { isAdmin: false, mine, coloured: [] }).group).toBe(
      'coverage',
    )
  })

  it('opens the paths to every coloured group', () => {
    expect(chartScope({ hl: 'groups' }, { isAdmin: false, mine, coloured: ['g1'] })).toEqual({
      group: 'access_group',
      accessGroups: ['g1'],
    })
    expect(chartScope({ hl: 'groups' }, { isAdmin: false, mine, coloured: ['g1', 'g2'] })).toEqual({
      group: 'access_group',
      accessGroups: ['g1', 'g2'],
    })
    expect(chartScope({ hl: 'groups' }, { isAdmin: false, mine, coloured: [] })).toEqual({})
  })

  it('keeps Needs fixing for admins', () => {
    expect(
      chartScope({ hl: 'fixing' }, { isAdmin: false, mine, coloured: [] }).group,
    ).toBeUndefined()
    expect(chartScope({ hl: 'fixing' }, { isAdmin: true, mine, coloured: [] }).group).toBe(
      'needs_fixing',
    )
  })
})

describe('what Who and Highlight ask the list for', () => {
  it('asks for the view of the highlight, narrowed to the unit', () => {
    expect(listScope({ who: 'mine' }, { isAdmin: false, mine })).toEqual({ view: 'my_unit' })
    expect(listScope({ who: 'mine', hl: 'leads' }, { isAdmin: false, mine })).toEqual({
      view: 'leads',
      unit: 'Sales / EMEA',
      client: undefined,
    })
    expect(
      listScope({ who: 'unit', unit: 'Sales', hl: 'questions' }, { isAdmin: false, mine }),
    ).toEqual({
      view: 'operations',
      unit: 'Sales',
      client: undefined,
    })
  })

  it('builds the rows of Groups and Needs fixing on the page', () => {
    expect(listScope({ hl: 'groups' }, { isAdmin: false, mine }).client).toBe('groups')
    expect(listScope({ hl: 'fixing' }, { isAdmin: true, mine }).client).toBe('fixing')
    expect(listScope({ hl: 'fixing' }, { isAdmin: false, mine }).client).toBeUndefined()
  })
})
