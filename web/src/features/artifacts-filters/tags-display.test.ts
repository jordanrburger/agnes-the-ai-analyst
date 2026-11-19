import { describe, expect, it } from 'vitest'
import type { ArtifactRowData } from './types'
import { accessHint, accessShort, publicLinksOn } from './columns'
import { isValidTag, normalizeTag, pickerTags } from './TagsField'
import { DEFAULT_DISPLAY, groupRows, parseDisplay, shows, withShown } from './Display'
import { hasViewChanges, sameDisplay, sameSearch, viewSearch } from './Views'
import { applyFacets } from '../../patterns/facets'

function row(extra: Partial<ArtifactRowData>): ArtifactRowData {
  return {
    id: 'a1',
    title: 'Plan',
    owner_user_id: 'u-owner',
    owner_name: 'Grace Hopper',
    capabilities: { edit: false, share: false, ask_agnes: false, public_links: true },
    ...extra,
  } as ArtifactRowData
}

describe('tags', () => {
  it('normalizes the way the server does', () => {
    expect(normalizeTag('  Q4   Review ')).toBe('q4 review')
  })

  it('accepts only tags the server accepts', () => {
    expect(isValidTag('Q4 review')).toBe(true)
    expect(isValidTag('   ')).toBe(false)
    expect(isValidTag('x'.repeat(41))).toBe(false)
    expect(isValidTag('bad\u0001tag')).toBe(false)
  })

  it('lists the tags on the artifact first, then the ones you use, most used first', () => {
    expect(
      pickerTags(
        [
          { tag: 'finance', count: 4 },
          { tag: 'board', count: 2 },
          { tag: 'weekly', count: 1 },
        ],
        ['board', 'q4 review'],
      ),
    ).toEqual(['q4 review', 'finance', 'board', 'weekly'])
  })
})

describe('grouping', () => {
  const rows = [
    row({ id: 'a', status: 'final', my_tags: ['q3', 'board'] }),
    row({ id: 'b', status: 'draft', my_tags: [] }),
    row({ id: 'c', status: 'trashed', my_tags: ['board'] }),
  ]
  it('orders status groups draft, final, trash and leaves out empty ones', () => {
    expect(groupRows(rows, 'status', null)?.map((g) => [g.label, g.rows.length])).toEqual([
      ['Draft', 1],
      ['Final', 1],
      ['In trash', 1],
    ])
    expect(groupRows(rows, 'none', null)).toBeUndefined()
  })
  it('puts a row under each of its tags, the filtered tags first and untagged last', () => {
    expect(groupRows(rows, 'tags', null, ['q3'])?.map((g) => g.label)).toEqual([
      'q3',
      'board',
      'No labels',
    ])
  })
  it('matches all of the ticked values when a facet asks for all', () => {
    const facet = { key: 'tags', label: 'Tags', values: (r: ArtifactRowData) => r.my_tags ?? [] }
    const sel = { tags: ['board', 'q3'] }
    expect(applyFacets(rows, [facet], sel).map((r) => r.id)).toEqual(['a', 'c'])
    expect(applyFacets(rows, [{ ...facet, match: 'all' as const }], sel).map((r) => r.id)).toEqual([
      'a',
    ])
  })
})

describe('saved views', () => {
  it('keeps the view, filters and sort, never the search, selection or view id', () => {
    expect(
      viewSearch({ view: 'mine', topic: 'x', q: 'hello', sel: 'a1', v: 'v1', sort: 'title' }),
    ).toEqual({
      view: 'mine',
      topic: 'x',
      sort: 'title',
    })
    expect(sameSearch({ topic: 'x', q: 'a' }, { topic: 'x' })).toBe(true)
    expect(sameSearch({ topic: 'x' }, { topic: 'y' })).toBe(false)
  })
  it('offers to save only once something differs from the plain view', () => {
    expect(hasViewChanges({ view: 'mine' })).toBe(false)
    expect(hasViewChanges({ q: 'search only' })).toBe(false)
    expect(hasViewChanges({ state: 'Draft' })).toBe(true)
    expect(hasViewChanges({ sort: 'updated' })).toBe(false)
    expect(
      sameDisplay(
        { group: 'none', hidden: ['a' as never, 'b' as never] },
        { group: 'none', hidden: ['b' as never, 'a' as never] },
      ),
    ).toBe(true)
  })
})

describe('stored settings', () => {
  it('falls back to defaults for anything it cannot read', () => {
    expect(parseDisplay({})).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay(null)).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay({ group: 'nonsense', hidden: 'tags' })).toEqual(DEFAULT_DISPLAY)
    expect(parseDisplay({ group: 'owner', hidden: ['tags', 'bogus'] })).toEqual({
      group: 'owner',
      hidden: ['tags', 'opens'],
    })
  })
})

describe('fields on grid cards', () => {
  it('keeps summary, tags and marks off cards until turned on, without touching the list', () => {
    expect(shows(DEFAULT_DISPLAY, 'tags', 'grid')).toBe(false)
    expect(shows(DEFAULT_DISPLAY, 'summary', 'grid')).toBe(false)
    expect(shows(DEFAULT_DISPLAY, 'marks', 'grid')).toBe(false)
    expect(shows(DEFAULT_DISPLAY, 'tags', 'list')).toBe(true)
    const on = withShown(DEFAULT_DISPLAY, ['tags', 'status', 'made_by', 'access', 'edited'], 'grid')
    expect(shows(on, 'tags', 'grid')).toBe(true)
    expect(shows(on, 'marks', 'grid')).toBe(false)
    expect(shows(on, 'summary', 'list')).toBe(true)
    expect(parseDisplay(JSON.parse(JSON.stringify(on)))).toEqual(on)
    expect(sameDisplay(on, DEFAULT_DISPLAY)).toBe(false)
  })
})

describe('public links turned off on the instance', () => {
  const off = { edit: true, share: true, ask_agnes: false, public_links: false }
  const publicRow = row({ visibility: 'public', access_label: 'only_owner', capabilities: off })

  it('labels a stored public row by its grants and explains why', () => {
    expect(publicLinksOn(publicRow)).toBe(false)
    expect(accessShort(publicRow)).toBe('Private')
    expect(
      accessShort(row({ visibility: 'public', access_label: 'selected', capabilities: off })),
    ).toBe('People and groups')
    expect(accessHint(publicRow, 'u-me')).toContain('Public links are turned off')
  })

  it('describes the grants in the hint of a stored public row', () => {
    const ownerOnly = accessHint(publicRow, 'u-me')
    expect(ownerOnly).toContain('Public links are turned off')
    expect(ownerOnly).not.toContain('people and groups')
    const everyone = accessHint(
      row({ visibility: 'public', access_label: 'everyone', capabilities: off }),
      'u-me',
    )
    expect(everyone).toContain('Everyone signed in can open it')
    const selected = accessHint(
      row({ visibility: 'public', access_label: 'selected', capabilities: off }),
      'u-me',
    )
    expect(selected).toContain('people and groups it is shared with')
  })

  it('keeps the public label while public links are on', () => {
    const on = row({ visibility: 'public', access_label: 'public' })
    expect(publicLinksOn(on)).toBe(true)
    expect(accessShort(on)).toBe('Public link')
  })
})
