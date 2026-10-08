import { describe, expect, it } from 'vitest'
import type { SharePreview, SharePreviewItem } from '../admin-agents/types'
import {
  agoText,
  areaBlocks,
  areaSummary,
  attentionRows,
  hiddenLabel,
  initialFold,
  listNames,
  memberView,
  metaParts,
  newSummary,
  rowBand,
  tailLabel,
  toggleFold,
  visibleRows,
  type AreaBlock,
} from './reviewModel'
import type { ShareRequest } from './requests'

const item = (extra: Partial<SharePreviewItem> = {}): SharePreviewItem => ({
  type: 'data_package',
  area: 'data',
  id: 'p1',
  name: 'Finance ledger',
  detail: null,
  href: null,
  acts_as_owner: null,
  can_change_data: null,
  group_has: false,
  catalog_slug: null,
  has_icon: false,
  ...extra,
})

const preview = (
  items: SharePreviewItem[],
  flags: string[] = [],
  extra: Partial<SharePreview> = {},
): SharePreview => ({
  agent_id: 'a1',
  group_id: 'g1',
  group_name: 'Sales Ops',
  is_everyone: false,
  items,
  everything_areas: [],
  truncated: {},
  area_counts: {},
  unresolved_areas: [],
  other_access: [],
  owner_only_connections: [],
  flags,
  ...extra,
})

const request = (everyone = false, row: Record<string, unknown> = {}): ShareRequest =>
  ({
    row: { owner_name: 'Dana Novak', owner_state: 'active', status: 'ready', ...row },
    request: { group: 'Sales Ops', is_everyone: everyone },
  }) as unknown as ShareRequest

const many = (n: number, extra: Partial<SharePreviewItem> = {}) =>
  Array.from({ length: n }, (_, i) => item({ id: `i${i}`, name: `Item ${i + 1}`, ...extra }))

const blockOf = (items: SharePreviewItem[], extra: Partial<SharePreview> = {}): AreaBlock =>
  areaBlocks(preview(items, [], extra))[0]!

describe('listNames', () => {
  it('joins with commas and “and”', () => {
    expect(listNames([])).toBe('')
    expect(listNames(['A'])).toBe('A')
    expect(listNames(['A', 'B'])).toBe('A and B')
    expect(listNames(['A', 'B', 'C'])).toBe('A, B and C')
  })
})

describe('attentionRows', () => {
  it('puts the subject first and names who acts as the owner', () => {
    const rows = attentionRows(
      request(),
      preview(
        [
          item({ type: 'connection', area: 'connections', name: 'HubSpot', acts_as_owner: true }),
          item({ type: 'connection', area: 'connections', name: 'Keboola', acts_as_owner: true }),
          item({ type: 'connection', area: 'connections', name: 'Slack', acts_as_owner: false }),
        ],
        ['acts_as_owner'],
      ),
    )
    expect(rows).toEqual([
      expect.objectContaining({
        tone: 'risk',
        subject: 'HubSpot and Keboola',
        predicate: 'act as Dana',
        detail: 'Sales Ops gets Dana’s rights there',
      }),
    ])
  })

  it('names the connections that can change data, in one short line', () => {
    const rows = attentionRows(
      request(),
      preview(
        [item({ type: 'connection', area: 'connections', name: 'HubSpot', can_change_data: true })],
        ['can_change_data'],
      ),
    )
    expect(rows).toEqual([
      expect.objectContaining({ subject: 'HubSpot', predicate: 'can change data' }),
    ])
    expect(rows[0]!.detail).toBeUndefined()
  })

  it('no longer lists “opens N new things” (the summary line says it)', () => {
    const rows = attentionRows(request(), preview(many(3), ['new_for_group']))
    expect(rows).toEqual([])
  })

  it('says an open area grows, by the owner’s name', () => {
    const rows = attentionRows(
      request(true),
      preview([], ['everyone', 'all_data', 'all_connections'], { everything_areas: ['data'] }),
    )
    expect(rows.map((r) => `${r.subject} ${r.predicate}`)).toEqual([
      'Everyone on the instance gets it',
      'All of Dana’s data and connections · open-ended',
    ])
    expect(rows[1]!.detail).toBe(
      'The list below is today’s. It grows whenever Dana gets more access.',
    )
  })

  it('says a draft in one line', () => {
    const [row] = attentionRows(request(), preview(many(1), ['draft']))
    expect(row).toMatchObject({ tone: 'caution', subject: 'Draft' })
    expect(row!.predicate).toBe('· the owner hasn’t finished it')
  })

  it('blocks first when the owner is deactivated, and says it once', () => {
    const rows = attentionRows(
      request(false, { owner_state: 'deactivated' }),
      preview(many(1), ['owner_deactivated', 'draft']),
    )
    expect(rows.map((r) => r.id)).toEqual(['owner_gone', 'draft'])
    expect(rows[0]).toMatchObject({
      tone: 'block',
      icon: 'userx',
      subject: 'Dana Novak is deactivated',
    })
  })

  it('warns when nothing is attached', () => {
    const rows = attentionRows(request(), preview([]))
    expect(rows).toEqual([
      expect.objectContaining({
        id: 'nothing',
        tone: 'caution',
        subject: 'Nothing attached yet',
        detail:
          'Sales Ops would get a chat with no data, skills or connections. Worth asking Dana to finish it.',
      }),
    ])
  })

  it('falls back to what the inventory knows without a preview', () => {
    const r = request(true)
    r.row = { ...r.row, reach: { tables_mode: 'all', connections_mode: 'selected' } } as never
    const rows = attentionRows(r, undefined)
    expect(rows.map((x) => x.id)).toEqual(['everyone', 'open'])
    expect(rows.every((x) => x.tone === 'risk')).toBe(true)
  })
})

describe('newSummary', () => {
  const counts = (c: Record<string, [number, number, number]>) =>
    Object.fromEntries(
      Object.entries(c).map(([k, [n, h, u]]) => [
        k,
        { total: n + h + u, new: n, has: h, unknown: u },
      ]),
    )

  it('counts the full total, not the rows shown, and leaves unknowns out of the ratio', () => {
    const p = preview(many(2), [], {
      area_counts: counts({ data: [18, 21, 0], memory: [0, 0, 4] }),
    })
    expect(newSummary(p)).toEqual({ fresh: 18, checked: 39, unchecked: 'Memory can’t be checked.' })
  })

  it('names unknowns in words when they are not only memory', () => {
    const p = preview([], [], { area_counts: counts({ data: [1, 1, 2], memory: [0, 0, 1] }) })
    expect(newSummary(p)?.unchecked).toBe('3 items can’t be checked.')
  })

  it('is absent for Everyone and when nothing could be checked', () => {
    expect(newSummary(preview([], [], { is_everyone: true }))).toBeNull()
    expect(newSummary(preview([], [], { area_counts: counts({ memory: [0, 0, 2] }) }))).toBeNull()
  })

  it('works from the rows when the server sent no counts', () => {
    expect(newSummary(preview([item(), item({ id: '2', group_has: true })]))).toEqual({
      fresh: 1,
      checked: 2,
      unchecked: null,
    })
  })
})

describe('areaBlocks and folding', () => {
  it('keeps the fixed order and areas that are open or unresolved', () => {
    const p = preview([item({ type: 'skill', area: 'skills', id: 's' }), item()])
    p.everything_areas = ['connections']
    p.unresolved_areas = ['memory']
    expect(areaBlocks(p).map((b) => [b.area, b.rows.length, b.open])).toEqual([
      ['data', 1, false],
      ['skills', 1, false],
      ['connections', 0, true],
      ['memory', 0, false],
    ])
  })

  it('sorts risky, then new, then can’t tell, then has it, alphabetically', () => {
    const rows = [
      item({ id: 'a', name: 'Zed has', group_has: true }),
      item({ id: 'b', name: 'Beta new' }),
      item({ id: 'c', name: 'Unknown', group_has: null }),
      item({ id: 'd', name: 'Risky', can_change_data: true, group_has: true }),
      item({ id: 'e', name: 'Alpha new' }),
      item({ id: 'f', name: 'Item 10' }),
      item({ id: 'g', name: 'Item 9' }),
    ]
    expect(blockOf(rows).rows.map((r) => r.name)).toEqual([
      'Risky',
      'Alpha new',
      'Beta new',
      'Item 9',
      'Item 10',
      'Unknown',
      'Zed has',
    ])
    expect(rowBand(rows[3]!)).toBe(0)
  })

  it('opens an area of five or fewer, in full', () => {
    const block = blockOf([
      ...many(1),
      ...many(4, { group_has: true }).map((r, i) => ({ ...r, id: `h${i}` })),
    ])
    expect(initialFold(block)).toBe('all')
    expect(visibleRows(block, 'all').hidden).toEqual([])
  })

  it('shows a big area’s risky and new rows and folds the rest', () => {
    const block = blockOf([
      ...many(3),
      ...many(8, { group_has: true }).map((r, i) => ({ ...r, id: `h${i}`, name: `Held ${i}` })),
    ])
    expect(initialFold(block)).toBe('partial')
    const { shown, hidden } = visibleRows(block, 'partial')
    expect(shown).toHaveLength(3)
    expect(hidden).toHaveLength(8)
    expect(hiddenLabel(hidden, false)).toBe('Show 8 they already have')
  })

  it('caps the new rows shown but never the risky ones', () => {
    const risky = many(3, { can_change_data: true }).map((r, i) => ({ ...r, id: `r${i}` }))
    const fresh = many(10).map((r, i) => ({ ...r, id: `n${i}`, name: `New ${i}` }))
    const { shown, hidden } = visibleRows(blockOf([...risky, ...fresh]), 'partial')
    expect(shown.filter((r) => r.can_change_data)).toHaveLength(3)
    expect(shown).toHaveLength(8)
    expect(hiddenLabel(hidden, false)).toBe('Show 5 more new')
  })

  it('folds an area with nothing new or risky, and opens it whole on click', () => {
    const block = blockOf(many(8, { group_has: true }))
    expect(initialFold(block)).toBe('closed')
    expect(toggleFold(block, 'closed')).toBe('all')
    expect(toggleFold(block, 'all')).toBe('closed')
    expect(initialFold(blockOf(many(2, { group_has: true })))).toBe('closed')
    expect(initialFold(blockOf(many(2, { group_has: null })), true)).toBe('all')
  })

  it('labels hidden rows by what they are', () => {
    expect(
      hiddenLabel(
        [...many(2), ...many(3, { group_has: true }), ...many(1, { group_has: null })],
        false,
      ),
    ).toBe('Show 2 more new · 1 can’t be checked · 3 they already have')
    expect(hiddenLabel(many(4, { group_has: null }), true)).toBe('Show 4 more')
  })
})

describe('tailLabel', () => {
  const stats = (b: AreaBlock, s: AreaBlock['stats']): AreaBlock => ({ ...b, stats: s })
  const base = blockOf(many(50))

  it('counts the rows left out at the cap, from the full totals', () => {
    expect(tailLabel(stats(base, { total: 62, new: 62, has: 0, unknown: 0 }), false)).toBe(
      '12 more, all new',
    )
    expect(tailLabel(stats(base, { total: 62, new: 59, has: 3, unknown: 0 }), false)).toBe(
      '12 more · 9 new · 3 they have',
    )
    expect(tailLabel(stats(base, { total: 62, new: 0, has: 0, unknown: 62 }), true)).toBe('12 more')
    expect(tailLabel(base, false)).toBeNull()
  })
})

describe('areaSummary', () => {
  it('uses the full counts, and lists risk tags', () => {
    const rows = [
      item({
        type: 'connection',
        area: 'connections',
        id: 'c1',
        can_change_data: true,
        acts_as_owner: true,
      }),
      item({ type: 'connection', area: 'connections', id: 'c2', acts_as_owner: true }),
    ]
    const block = {
      ...blockOf(rows),
      stats: { total: 5, new: 2, has: 3, unknown: 0 },
    }
    expect(areaSummary(block, 'Hugo', false)).toEqual({
      fresh: '2 new',
      rest: '3 have it',
      risks: [
        { kind: 'change', label: '1 changes data' },
        { kind: 'acts', label: '2 as Hugo' },
      ],
    })
  })

  it('says when everything is already held, or cannot be checked', () => {
    const held = blockOf(many(6, { group_has: true }))
    expect(areaSummary(held, 'Hugo', false).rest).toBe('all 6 they already have')
    const memory = blockOf(many(4, { type: 'memory_domain', area: 'memory', group_has: null }))
    expect(areaSummary(memory, 'Hugo', false).rest).toBe('can’t be checked')
    expect(areaSummary(held, 'Hugo', true)).toEqual({ fresh: null, rest: null, risks: [] })
  })
})

describe('metaParts', () => {
  it('says only how many tables a package holds, and sorts the names naturally', () => {
    expect(
      metaParts(
        item({ detail: '10 tables', tables: ['t10', 't2', 'Alpha', 't1'], table_count: 10 }),
      ),
    ).toEqual({ lead: '10 tables', tables: ['Alpha', 't1', 't2', 't10'], moreTables: 6 })
  })

  it('names a collection by its kind, since the type label is gone', () => {
    expect(metaParts(item({ type: 'collection', area: 'data', detail: 'Close steps' })).lead).toBe(
      'Collection · Close steps',
    )
    expect(metaParts(item({ type: 'collection', detail: null })).lead).toBe('Collection')
  })

  it('leaves any other detail as it is', () => {
    expect(metaParts(item({ type: 'skill', detail: 'Exports a CSV' }))).toEqual({
      lead: 'Exports a CSV',
      tables: [],
      moreTables: 0,
    })
  })
})

describe('memberView', () => {
  const m = (id: string, name: string, active = true) => ({
    user_id: id,
    email: `${id}@example.com`,
    name,
    active,
  })

  it('lists active members, then the owner, then deactivated, and counts only the first', () => {
    const view = memberView(
      [m('o', 'Hugo'), m('d', 'Dawit', false), m('b', 'Bram'), m('a', 'Ana')],
      'o',
    )
    expect(view.ordered.map((p) => p.user_id)).toEqual(['a', 'b', 'o', 'd'])
    expect(view.counted).toBe(2)
  })
})

describe('agoText', () => {
  it('reads “just now” inside the first hour', () => {
    expect(agoText(60_000, '<1 h')).toBe('just now')
    expect(agoText(3 * 86_400_000, '3 days')).toBe('3 days ago')
  })
})
