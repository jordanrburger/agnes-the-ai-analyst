import { describe, expect, it } from 'vitest'
import type { KnowledgeMemoryItem } from './memory'
import {
  CHECKED,
  CONFLICT,
  HISTORY,
  IN_USE,
  NEEDS_MY_ACTION,
  OUT_OF_DATE,
  areaHref,
  foldedFor,
  fromMemoryItem,
  memoryAskSelection,
  appliesDetail,
  layerOf,
  memoryFacets,
  memoryGroupings,
  memoryMark,
  metaLine,
} from './memoryGroups'

function item(over: Partial<KnowledgeMemoryItem>): KnowledgeMemoryItem {
  return {
    id: 'mi1',
    title: 'Returns window',
    statement: 'Returns take thirty days.',
    state: 'active',
    verification: 'unverified',
    checked_at: null,
    disputed: false,
    dismissed: false,
    reaches_me: true,
    domain_ids: ['d-sales'],
    domain_names: ['Sales'],
    domain_slugs: ['sales'],
    scope: 'all',
    applies_to: 'Company',
    evidence_count: 0,
    updated_at: '2026-10-03T09:00:00Z',
    retired_at: null,
    conflicts_with: [],
    settled_by: null,
    review_proposal_id: null,
    needs_action: false,
    can_retire: false,
    in_my_areas: false,
    ...over,
  }
}

const row = (over: Partial<KnowledgeMemoryItem>) => fromMemoryItem(item(over))

describe('memory rows', () => {
  it('puts active items in use and retired or dismissed ones in history', () => {
    expect(row({}).state).toBe(IN_USE)
    expect(row({ disputed: true }).state).toBe(IN_USE)
    expect(row({ state: 'retired' }).state).toBe(HISTORY)
    expect(row({ dismissed: true }).state).toBe(HISTORY)
  })

  it('marks conflicts first, then out of date, then checked, and leaves the rest quiet', () => {
    expect(memoryMark(item({ disputed: true, verification: 'verified' }))?.label).toBe(CONFLICT)
    expect(memoryMark(item({ verification: 'failing' }))?.label).toBe(OUT_OF_DATE)
    expect(memoryMark(item({ verification: 'verified' }))?.label).toBe(CHECKED)
    expect(memoryMark(item({ verification: 'unverified' }))).toBeNull()
    expect(memoryMark(item({ state: 'retired', disputed: true }))).toBeNull()
    expect(memoryMark(item({ dismissed: true, verification: 'verified' }))).toBeNull()
  })

  it('reads the statement alone, since area and status have their own columns', () => {
    expect(metaLine(row({}))).toBe('Returns take thirty days.')
    expect(metaLine(row({ state: 'retired' }))).toBe('Returns take thirty days.')
    expect(metaLine(row({ domain_names: [], statement: 'A\n  B' }))).toBe('A B')
  })

  it('names the other side of a conflict instead of the statement', () => {
    const other = {
      kind: 'item' as const,
      id: 'mi2',
      title: 'Returns take 14 days',
      statement: 'x',
    }
    expect(metaLine(row({ disputed: true, conflicts_with: [other] }))).toBe(
      'Conflicts with “Returns take 14 days”',
    )
    expect(metaLine(row({ disputed: true, conflicts_with: [] }))).toBe(
      'Conflicts with a newer statement',
    )
  })

  it('links the area page to people who can open it', () => {
    expect(areaHref(row({}), false)).toBe('/memory/d/sales')
    expect(areaHref(row({ reaches_me: false }), false)).toBeNull()
    expect(areaHref(row({ reaches_me: false }), true)).toBe('/memory/d/sales')
    expect(areaHref(row({ domain_slugs: [] }), true)).toBeNull()
  })
})

describe('memory grouping', () => {
  it('pins Needs you first, then Conflicts, In use and History', () => {
    const status = memoryGroupings(() => null).find((g) => g.id === 'status')!
    expect(status.order).toEqual(['Needs you', 'Conflicts', 'Out of date', 'In use', 'History'])
    expect(status.groupOf!(row({ needs_action: true }))).toBe('Needs you')
    expect(status.groupOf!(row({ disputed: true }))).toBe('Conflicts')
    expect(status.groupOf!(row({}))).toBe('In use')
    expect(status.groupOf!(row({ state: 'retired' }))).toBe('History')
  })

  it('gives every row a status, Not checked when nothing is known', () => {
    expect(row({}).mark.label).toBe('Not reviewed')
    expect(row({ needs_action: true }).mark.label).toBe('Waiting on you')
    expect(row({ state: 'retired' }).mark.label).toBe('Retired')
  })
})

describe('memory filters', () => {
  it('offers Needs my action only when something waits for the viewer', () => {
    const plain = [row({})]
    const waiting = [row({ id: 'mi2', needs_action: true })]
    const labels = (rows: ReturnType<typeof row>[]) => memoryFacets(rows).map((f) => f.label)
    expect(labels(plain)).not.toContain(NEEDS_MY_ACTION)
    expect(labels([...plain, ...waiting])).toContain(NEEDS_MY_ACTION)
  })

  it('always offers the status mark filter, since every row has a status', () => {
    expect(memoryFacets([row({})]).map((f) => f.key)).toEqual(['status', 'area', 'applies', 'mark'])
  })

  it('says who an item applies to, in words', () => {
    expect(layerOf({ scope: 'all', applies_to: 'Company' })).toBe('Company')
    expect(appliesDetail({ scope: 'group:g1', applies_to: 'Finance team' })).toBe(
      'Finance team. Agents use it only for people in this group.',
    )
  })

  it('splits an asked-for word into the status or mark filter', () => {
    const intent = {
      kinds: [CONFLICT, HISTORY, CONFLICT],
      people: [],
      scope: null,
      sinceDays: null,
      text: '',
    }
    expect(memoryAskSelection(intent)).toEqual({ status: [HISTORY], mark: [CONFLICT] })
  })

  it('opens history when nothing is in use, so the list is never a closed door', () => {
    const folded = new Set([`status:${HISTORY}`])
    expect(foldedFor([row({}), row({ state: 'retired' })], folded)).toBe(folded)
    expect(foldedFor([row({ state: 'retired' })], folded).has(`status:${HISTORY}`)).toBe(false)
    expect(foldedFor([], folded)).toBe(folded)
  })
})
