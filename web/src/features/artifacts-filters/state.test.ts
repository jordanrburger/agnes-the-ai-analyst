import { describe, expect, it } from 'vitest'
import { formatTimestamp } from '../../patterns'
import { applyFacets } from '../../patterns/facets'
import type { ArtifactRowData } from './types'
import { dateText } from './columns'
import { editedBuckets, rowFacets } from './rowFacets'
import { findSystem } from './Systems'
import type { ContentSystemRow } from './ContentSystems'
import type { DesignSystemRow } from './DesignSystems'
import {
  clearFilters,
  isFiltered,
  isSentToMe,
  listQuery,
  nextSearch,
  ownerIdsToNames,
  placeOf,
  searchHref,
  selectionOf,
  sortOf,
  splitValues,
  validateSearch,
  withSelection,
  withoutStatusFilter,
} from './state'

describe('validateSearch', () => {
  it('keeps known values and drops unknown ones', () => {
    expect(
      validateSearch({
        view: 'shared',
        status: 'final',
        q: ' pricing ',
        owner: 'Priya Raman, You',
        sort: 'title',
      }),
    ).toEqual({
      view: 'shared',
      state: 'Final',
      q: 'pricing',
      owner: 'Priya Raman,You',
      sort: 'title',
    })
    expect(validateSearch({ view: 'all', status: 'archived', sort: 'random', x: 'y' })).toEqual({})
  })

  it('keeps values a link wrote as bare numbers, booleans or arrays', () => {
    expect(validateSearch({ q: 2024, tag: true, topic: ['a', 'b', 'a'] })).toEqual({
      q: '2024',
      tags: 'true',
      topic: 'a,b',
    })
  })

  it('reads status and live data links, old and new, as filters', () => {
    expect(validateSearch({ live: '1' })).toEqual({ data: 'Live data' })
    expect(validateSearch({ data: 'Live data,Static' })).toEqual({ data: 'Live data,Static' })
    expect(validateSearch({ status: 'final' })).toEqual({ state: 'Final' })
    expect(validateSearch({ state: 'Draft', status: 'final' })).toEqual({ state: 'Draft,Final' })
    expect(validateSearch({ view: 'trash', state: 'Draft' })).toEqual({ status: 'trashed' })
    expect(nextSearch({ live: true, data: 'Static' } as never)).toEqual({ data: 'Static' })
  })

  it('reads the keyword chips on an artifact page as a topic filter', () => {
    expect(validateSearch({ keyword: 'pricing' })).toEqual({ topic: 'pricing' })
    expect(validateSearch({ keyword: ' Revenue   Q3 ' })).toEqual({ topic: 'revenue q3' })
    expect(validateSearch({ keyword: 'pricing', topic: 'churn' })).toEqual({
      topic: 'churn,pricing',
    })
    expect(nextSearch({ keyword: 'pricing', topic: 'churn' } as never)).toEqual({ topic: 'churn' })
  })

  it('ignores status values that are not a status', () => {
    expect(validateSearch({ status: 'constructor' })).toEqual({})
    expect(validateSearch({ status: '__proto__' })).toEqual({})
  })

  it('keeps the saved view a link names', () => {
    expect(validateSearch({ v: 'v123', view: 'mine' })).toEqual({ view: 'mine', v: 'v123' })
  })

  it('keeps only a search on the recently opened view', () => {
    expect(validateSearch({ view: 'recent', q: 'board', owner: 'You' })).toEqual({
      view: 'recent',
      q: 'board',
    })
    expect(validateSearch({ view: 'recent' })).toEqual({ view: 'recent' })
  })

  it('treats systems as a place with only a search', () => {
    expect(validateSearch({ view: 'systems', q: 'memo', owner: 'You', live: '1' })).toEqual({
      view: 'systems',
      q: 'memo',
    })
    expect(placeOf({ view: 'systems' })).toBe('systems')
  })

  it('opens old design and content system links on the Systems tab', () => {
    expect(validateSearch({ view: 'design-systems', sel: 'brand' })).toEqual({
      view: 'systems',
      sel: 'design:brand',
    })
    expect(validateSearch({ view: 'content-systems', sel: 'data-report' })).toEqual({
      view: 'systems',
      sel: 'content:data-report',
    })
    expect(validateSearch({ view: 'content-systems', q: 'report' })).toEqual({
      view: 'systems',
      q: 'report',
    })
  })

  it('treats tags as a filter of several values, matching all of them unless asked for any', () => {
    expect(placeOf({ tags: 'to-read' })).toBe('all')
    expect(validateSearch({ tag: 'a' })).toEqual({ tags: 'a' })
    expect(validateSearch({ tags: 'a,b', tag: 'c', tagmatch: 'any' })).toEqual({
      tags: 'a,b,c',
      tagmatch: 'any',
    })
    expect(validateSearch({ tagmatch: 'any' })).toEqual({ tagmatch: 'any' })
    expect(validateSearch({ tag: 'a,b' })).toEqual({ tags: 'a\\,b' })
    expect(listQuery({ tags: 'to-read' }).tag).toBe('to-read')
    expect(listQuery({ tags: 'a,b' }).tag).toBe('a')
    expect(listQuery({ tags: 'a,b', tagmatch: 'any' }).tag).toBeUndefined()
    expect(listQuery({ tags: 'a', tagmatch: 'any' }).tag).toBeUndefined()
    expect(clearFilters({ tags: 'to-read', topic: 'x' })).toEqual({})
  })

  it('accepts best match only while searching, and view=trash as the trash', () => {
    expect(validateSearch({ sort: 'relevance' })).toEqual({})
    expect(validateSearch({ sort: 'relevance', q: 'x' })).toEqual({ q: 'x', sort: 'relevance' })
    expect(validateSearch({ view: 'trash' })).toEqual({ status: 'trashed' })
  })
})

describe('places', () => {
  it('derives where you are from the URL', () => {
    expect(placeOf({})).toBe('all')
    expect(placeOf({ view: 'mine', state: 'Draft' })).toBe('mine')
    expect(placeOf({ view: 'shared' })).toBe('shared')
    expect(placeOf({ watching: true })).toBe('watching')
    expect(placeOf({ status: 'trashed' })).toBe('trash')
  })
})

describe('sorting and loading', () => {
  it('always honours the chosen sort; best match only while searching', () => {
    expect(sortOf({})).toBe('updated')
    expect(sortOf({ q: 'x' })).toBe('relevance')
    expect(sortOf({ sort: 'title' })).toBe('title')
  })

  it('asks the server for the place, the search and one topic, and filters the rest in the browser', () => {
    expect(listQuery({ view: 'mine', topic: 'pricing', state: 'Draft', q: 'x' })).toEqual({
      view: 'mine',
      include_trashed: false,
      q: 'x',
      keyword: 'pricing',
      limit: 200,
      offset: 0,
      sort: 'relevance',
    })
    expect(listQuery({ status: 'trashed' })).toMatchObject({
      include_trashed: true,
      status: 'trashed',
    })
    expect(listQuery({ watching: true }).watching).toBe(true)
    expect(listQuery({ topic: 'pricing,churn' }).keyword).toBeUndefined()
    expect(listQuery({ topic: 'pricing,churn', topicmatch: 'all' }).keyword).toBe('pricing')
  })
})

describe('filters', () => {
  it('drops a Draft or Final filter, old ?status= links included, while Draft/Final is off', () => {
    expect(withoutStatusFilter(validateSearch({ status: 'draft', view: 'mine' }))).toEqual({
      view: 'mine',
    })
    expect(withoutStatusFilter({ state: 'Final,Running' })).toEqual({ state: 'Running' })
    expect(withoutStatusFilter({ status: 'trashed' })).toEqual({ status: 'trashed' })
  })

  it('maps the URL to a multi-value selection and back', () => {
    const sel = selectionOf({ owner: 'You,Priya Raman', data: 'Live data' })
    expect(sel).toEqual({ data: ['Live data'], owner: ['You', 'Priya Raman'] })
    expect(withSelection({ view: 'mine' }, { topic: ['a', 'b'] })).toMatchObject({
      view: 'mine',
      topic: 'a,b',
      owner: undefined,
    })
    expect(splitValues(' a , ,b ')).toEqual(['a', 'b'])
    const comma = withSelection({}, { owner: ['Raman, Priya', 'You'] })
    expect(comma.owner).toBe('Raman\\, Priya,You')
    expect(selectionOf(comma)).toEqual({ owner: ['Raman, Priya', 'You'] })
  })

  it('turns an owner id from an old bookmark into the owner filter people see', () => {
    const rows = [{ owner_user_id: 'u-7', owner_name: 'Priya Raman' }] as ArtifactRowData[]
    const name = (row: ArtifactRowData) => row.owner_name ?? ''
    expect(ownerIdsToNames('u-7', rows, name)).toBe('Priya Raman')
    expect(ownerIdsToNames('Priya Raman', rows, name)).toBeUndefined()
  })

  it('clearing every filter keeps the place and the sort', () => {
    expect(clearFilters({ view: 'mine', topic: 't', sort: 'title' })).toEqual({
      view: 'mine',
      sort: 'title',
    })
    expect(isFiltered({ status: 'trashed' })).toBe(false)
    expect(isFiltered({ state: 'Draft' })).toBe(true)
    expect(isFiltered({ edited: 'Today' })).toBe(true)
  })

  it('counts as sent to you only what reached you directly or through one of your groups', () => {
    expect(isSentToMe({ shared_directly: true, via_group_ids: [] })).toBe(true)
    expect(isSentToMe({ shared_directly: false, via_group_ids: ['g-fin'] })).toBe(true)
    expect(isSentToMe({ shared_directly: false, via_group_ids: ['everyone'] })).toBe(false)
    expect(isSentToMe({ shared_directly: false, via_group_ids: [] })).toBe(false)
    expect(isSentToMe({ shared_directly: false })).toBe(false)
  })

  it('ORs values within a filter and ANDs across filters', () => {
    const row = (id: string, extra: Partial<ArtifactRowData>) =>
      ({ id, owner_user_id: 'u2', owner_name: 'Priya Raman', ...extra }) as ArtifactRowData
    const rows = [
      row('a', { owner_user_id: 'me', access_label: 'only_owner' }),
      row('b', { access_label: 'everyone' }),
      row('c', { owner_name: 'Jonas Weber', access_label: 'everyone' }),
    ]
    const facets = rowFacets('me', 'all')
    const ids = (sel: Record<string, string[]>) => applyFacets(rows, facets, sel).map((r) => r.id)
    expect(ids({ owner: ['You', 'Priya Raman'] })).toEqual(['a', 'b'])
    expect(ids({ owner: ['You', 'Priya Raman'], access: ['Everyone'] })).toEqual(['b'])
    expect(rowFacets('me', 'mine').map((f) => f.key)).not.toContain('owner')
  })

  it('puts an edit in every window it falls in', () => {
    const now = new Date('2026-10-05T12:00:00')
    expect(editedBuckets('2026-10-05T08:00:00', now)).toEqual([
      'Today',
      'Last 7 days',
      'Last 30 days',
    ])
    expect(editedBuckets('2026-09-20T08:00:00', now)).toEqual(['Last 30 days'])
    expect(editedBuckets('2026-01-01T08:00:00', now)).toEqual(['Older than 30 days'])
    expect(editedBuckets(null, now)).toEqual([])
  })
})

describe('links', () => {
  it('builds shareable addresses', () => {
    expect(searchHref({ watching: true })).toBe('/artifacts?watching=true')
    expect(searchHref({})).toBe('/artifacts')
  })
})

describe('dateText', () => {
  it('uses the shared timestamp format, with the exact time on hover', () => {
    const now = new Date('2026-10-05T12:00:00Z')
    expect(dateText('2026-10-05T10:00:00Z', now).label).toBe(
      formatTimestamp('2026-10-05T10:00:00Z', { now }),
    )
    expect(dateText('2026-09-05T12:00:00Z', now).title).toMatch(/2026/)
    expect(dateText(null, now).label).toBe('—')
  })
})

describe('validateSearch — Edited', () => {
  it('keeps the widest of several nested ranges and renames the old Older', () => {
    expect(validateSearch({ edited: 'Today,Last 30 days' }).edited).toBe('Last 30 days')
    expect(validateSearch({ edited: 'Older' }).edited).toBe('Older than 30 days')
    expect(validateSearch({ edited: 'Someday' }).edited).toBeUndefined()
  })
})

describe('display layout', () => {
  it('reads a stored grid and treats anything else as the list', async () => {
    const { parseDisplay, layoutOf, isDefaultDisplay } = await import('./Display')
    expect(layoutOf(parseDisplay({ group: 'none', hidden: ['created'], layout: 'grid' }))).toBe(
      'grid',
    )
    expect(layoutOf(parseDisplay({ group: 'none', hidden: ['created'], layout: 'tiles' }))).toBe(
      'list',
    )
    expect(layoutOf(parseDisplay({ group: 'none', hidden: ['created'] }))).toBe('list')
    expect(isDefaultDisplay({ group: 'none', hidden: ['created'], layout: 'grid' })).toBe(false)
  })

  it('keeps Opens hidden for choices saved before it existed, and shown once ticked', async () => {
    const { parseDisplay, isDefaultDisplay, shows, storedDisplay } = await import('./Display')
    const old = parseDisplay({ group: 'none', hidden: ['created'] })
    expect(shows(old, 'opens')).toBe(false)
    expect(isDefaultDisplay(old)).toBe(true)
    const ticked = { ...old, hidden: ['created' as const] }
    expect(shows(parseDisplay(JSON.parse(JSON.stringify(storedDisplay(ticked)))), 'opens')).toBe(
      true,
    )
  })
})

describe('systems tab', () => {
  it('keeps only a search on the systems tab', async () => {
    const { validateSearch, placeOf } = await import('./state')
    const search = validateSearch({ view: 'systems', q: 'report', state: 'Final' })
    expect(search).toEqual({ view: 'systems', q: 'report' })
    expect(placeOf(search)).toBe('systems')
  })

  it('opens the kind that was selected when a design system and a content system share a slug', () => {
    const design = [{ id: 'ds_1', slug: 'data-report' } as DesignSystemRow]
    const content = [{ ref: 'agnes/data-report@2', kind: 'starter' } as ContentSystemRow]
    expect(findSystem('content:data-report', design, content)?.kind).toBe('content')
    expect(findSystem('design:data-report', design, content)?.kind).toBe('design')
  })
})

describe('saved views while Draft/Final is off', () => {
  it('reads an untouched view as clean and keeps its Draft/Final filter and grouping on save', async () => {
    const { keepingHiddenStatus, sameDisplay, sameSearch, shownView } = await import('./Views')
    const stored = {
      search: { view: 'mine' as const, state: 'Final,Running' },
      display: { group: 'status' as const, hidden: ['created' as const] },
    }
    const shown = shownView(stored, false)
    expect(shown).toEqual({
      search: { view: 'mine', state: 'Running' },
      display: { group: 'none', hidden: ['created'] },
    })
    expect(sameSearch(withoutStatusFilter(stored.search), shown.search)).toBe(true)
    expect(sameDisplay({ ...stored.display, group: 'none' }, shown.display)).toBe(true)
    expect(shownView(stored, true)).toBe(stored)

    const renamedAsShown = keepingHiddenStatus(shown, stored, false)
    expect(renamedAsShown).toEqual(stored)
    const narrowed = keepingHiddenStatus(
      { search: { view: 'mine' }, display: { group: 'kind', hidden: [] } },
      stored,
      false,
    )
    expect(narrowed).toEqual({
      search: { view: 'mine', state: 'Final' },
      display: { group: 'kind', hidden: [] },
    })
    const edited = {
      search: { view: 'mine' as const },
      display: { group: 'none' as const, hidden: [] },
    }
    expect(keepingHiddenStatus(edited, stored, true)).toBe(edited)
  })
})
