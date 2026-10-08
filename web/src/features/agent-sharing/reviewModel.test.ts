import { describe, expect, it } from 'vitest'
import type { SharePreview, SharePreviewItem } from '../admin-agents/types'
import { agoText, areaBlocks, attentionRows, listNames, metaParts, newMeter } from './reviewModel'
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

const preview = (items: SharePreviewItem[], flags: string[] = []): SharePreview => ({
  agent_id: 'a1',
  group_id: 'g1',
  group_name: 'Sales Ops',
  is_everyone: false,
  items,
  everything_areas: [],
  truncated: {},
  unresolved_areas: [],
  other_access: [],
  owner_only_connections: [],
  flags,
})

const request = (everyone = false): ShareRequest =>
  ({
    row: { owner_name: 'Dana Novak', owner_state: 'active', status: 'ready' },
    request: { group: 'Sales Ops', is_everyone: everyone },
  }) as unknown as ShareRequest

describe('listNames', () => {
  it('joins with commas and “and”', () => {
    expect(listNames([])).toBe('')
    expect(listNames(['A'])).toBe('A')
    expect(listNames(['A', 'B'])).toBe('A and B')
    expect(listNames(['A', 'B', 'C'])).toBe('A, B and C')
  })
})

describe('attentionRows', () => {
  it('names the connections that run as the owner', () => {
    const rows = attentionRows(
      request(),
      preview(
        [
          item({ type: 'connection', area: 'connections', name: 'Keboola', acts_as_owner: true }),
          item({ type: 'connection', area: 'connections', name: 'Slack', acts_as_owner: false }),
        ],
        ['acts_as_owner'],
      ),
    )
    expect(rows).toEqual([
      expect.objectContaining({
        tone: 'risk',
        title: 'Keboola runs with Dana’s own login',
        detail: 'Sales Ops can do in Keboola whatever Dana can.',
      }),
    ])
  })

  it('counts what is new and names the first two', () => {
    const rows = attentionRows(
      request(),
      preview(
        [
          item({ id: '1', name: 'Ledger' }),
          item({ id: '2', name: 'Checklist' }),
          item({ id: '3', name: 'CSV' }),
          item({ id: '4', name: 'Has it', group_has: true }),
        ],
        ['new_for_group'],
      ),
    )
    expect(rows[0]).toMatchObject({
      tone: 'info',
      title: 'Opens 3 things Sales Ops doesn’t have yet',
      detail: 'Ledger, Checklist and 1 more.',
    })
  })

  it('says an open area grows, by the owner’s name', () => {
    const rows = attentionRows(
      request(true),
      preview([], ['everyone', 'all_data', 'all_connections']),
    )
    expect(rows.map((r) => r.title)).toEqual([
      'Everyone on the instance gets it',
      'Uses all of Dana’s data and connections',
    ])
    expect(rows[1]!.detail).toBe(
      'The list below is today’s. It grows whenever Dana gets more access.',
    )
  })

  it('falls back to the inventory’s chips without a preview', () => {
    const r = request(true)
    r.row = { ...r.row, reach: { tables_mode: 'all', connections_mode: 'selected' } } as never
    const rows = attentionRows(r, undefined)
    expect(rows.map((x) => x.title)).toEqual(['Everyone', 'All of Dana’s data'])
    expect(rows.every((x) => x.tone === 'risk')).toBe(true)
  })
})

describe('newMeter', () => {
  it('counts new items out of everything listed', () => {
    const items = [
      item(),
      item({ id: '2' }),
      item({ id: '3', group_has: true }),
      item({ id: '4', group_has: null }),
    ]
    expect(newMeter(items)).toEqual({ fresh: 2, total: 4 })
  })

  it('is absent when the group says nothing about the items', () => {
    expect(newMeter([item({ group_has: null })])).toBeNull()
    expect(newMeter([])).toBeNull()
  })
})

describe('areaBlocks', () => {
  it('keeps the fixed order and areas that are open or unresolved', () => {
    const p = preview([item({ type: 'skill', area: 'skills', id: 's' }), item()])
    p.everything_areas = ['connections']
    p.unresolved_areas = ['memory']
    p.truncated = { connections: 3 }
    expect(areaBlocks(p).map((b) => [b.area, b.rows.length, b.open, b.more])).toEqual([
      ['data', 1, false, 0],
      ['skills', 1, false, 0],
      ['connections', 0, true, 3],
      ['memory', 0, false, 0],
    ])
  })
})

describe('metaParts', () => {
  it('splits a package’s table names out', () => {
    expect(
      metaParts(item({ detail: '4 tables · gl_entries, gl_accounts, fx_rates and 1 more' })),
    ).toEqual({
      lead: '4 tables',
      names: ['gl_entries', 'gl_accounts', 'fx_rates'],
      tail: 'and 1 more',
    })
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
      names: [],
      tail: '',
    })
  })
})

describe('agoText', () => {
  it('reads “just now” inside the first hour', () => {
    expect(agoText(60_000, '<1 h')).toBe('just now')
    expect(agoText(3 * 86_400_000, '3 days')).toBe('3 days ago')
  })
})
