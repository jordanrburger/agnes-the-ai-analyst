import { describe, expect, it } from 'vitest'
import type { SharePreview, SharePreviewItem } from '../admin-agents/types'
import {
  agoText,
  composition,
  groupItems,
  alreadyTheirs,
  confirmWord,
  itemMeta,
  listNames,
  lowHeadline,
  lowSentence,
  memberView,
  summaryLines,
  tier2,
  uncheckedItems,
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

const summary = (extra: Partial<SharePreview['summary']> = {}): SharePreview['summary'] => ({
  who: { people: 3, group_name: 'Sales Ops', is_everyone: false },
  whose_login: { owner_connections: [], each_person: true, shared_connections: [], known: true },
  can_change: [],
  new_access: {
    new_count: 5,
    has_count: 0,
    total_count: 5,
    memory_count: 1,
    unchecked_count: 0,
    open_ended: false,
    open_areas: [],
  },
  ...extra,
})

const preview = (items: SharePreviewItem[], extra: Partial<SharePreview> = {}): SharePreview => ({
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
  flags: [],
  severity: 'review',
  severity_reasons: [],
  why: '',
  summary: summary(),
  ...extra,
})

const req = (everyone = false, row: Record<string, unknown> = {}): ShareRequest =>
  ({
    row: {
      owner_name: 'Dana Novak',
      owner_state: 'active',
      status: 'ready',
      reach: {
        tables_mode: 'selected',
        plugins_mode: 'selected',
        connections_mode: 'selected',
        memory_mode: 'selected',
      },
      ...row,
    },
    request: {
      group: everyone ? 'Everyone' : 'Sales Ops',
      is_everyone: everyone,
      member_count: 3,
    },
  }) as unknown as ShareRequest

const texts = (lines: ReturnType<typeof summaryLines>) =>
  lines.map((l) => `${l.key}: ${l.segs.map((s) => s.text).join('')}`)

describe('listNames', () => {
  it('reads as a list', () => {
    expect(listNames([])).toBe('')
    expect(listNames(['A'])).toBe('A')
    expect(listNames(['A', 'B'])).toBe('A and B')
    expect(listNames(['A', 'B', 'C'])).toBe('A, B and C')
  })
})

describe('summaryLines', () => {
  it('says who, whose login and what can change, in that order; the dialog adds what is new', () => {
    const p = preview([], {
      summary: summary({
        whose_login: {
          owner_connections: ['Keboola'],
          each_person: false,
          shared_connections: [],
          known: true,
        },
      }),
      severity_reasons: ['acts_as_owner', 'new_access'],
    })
    const lines = summaryLines(req(), p)
    expect(texts(lines)).toEqual([
      'who: 3 people besides Dana in Sales Ops, and anyone added later',
      'login: Keboola runs as Dana. Sales Ops can do there what Dana can.',
      'change: Nothing. Everything is read-only.',
    ])
    expect(lines.map((l) => l.tone)).toEqual([null, 'warn', null])
    expect(texts(summaryLines(req(), p, { withNew: true }))[3]).toBe(
      'new: 5 things they can’t reach today, plus 1 memory area',
    )
  })

  it('colours risky lines danger for a tool that writes as the owner, and names the tool', () => {
    const p = preview([], {
      severity_reasons: ['writes_as_owner', 'acts_as_owner'],
      summary: summary({
        whose_login: {
          owner_connections: ['HubSpot'],
          each_person: false,
          shared_connections: [],
          known: true,
        },
        can_change: ['HubSpot · update deal stage'],
      }),
    })
    const lines = summaryLines(req(), p)
    const by = Object.fromEntries(lines.map((l) => [l.key, l]))
    expect(by.change!.tone).toBe('risk')
    expect(by.login!.tone).toBe('risk')
    expect(by.change!.segs[0]).toEqual({ text: 'HubSpot · update deal stage', bold: true })
  })

  it('says each person’s own login, and names shared service logins', () => {
    const p = preview([], {
      summary: summary({
        whose_login: {
          owner_connections: [],
          each_person: true,
          shared_connections: ['Slack', 'BigQuery'],
          known: true,
        },
      }),
    })
    expect(texts(summaryLines(req(), p))[1]).toBe(
      'login: Each person’s own login. Slack and BigQuery use shared service logins.',
    )
  })

  it('swaps in Scope for an open-ended request, and Everyone gets its own Who', () => {
    const p = preview([], {
      is_everyone: true,
      severity_reasons: ['everyone', 'open_data'],
      summary: summary({
        who: { people: 49, group_name: 'Everyone', is_everyone: true },
        new_access: {
          new_count: null,
          has_count: 0,
          total_count: 4,
          memory_count: 0,
          unchecked_count: 4,
          open_ended: true,
          open_areas: ['data', 'connections'],
        },
      }),
    })
    const lines = summaryLines(req(true, { owner_name: 'Maximilian van den Berg' }), p)
    expect(lines.map((l) => l.key)).toEqual(['who', 'scope', 'login', 'change'])
    expect(texts(lines)[0]).toBe('who: Everyone: 49 people, and every person who joins later')
    expect(texts(lines)[1]).toBe(
      'scope: All of Maximilian’s data and connections. Grows with Maximilian’s access.',
    )
    expect(lines[0]!.tone).toBe('risk')
    expect(lines[1]!.tone).toBe('risk')
  })

  it('says no new data or connections, and what could not be checked', () => {
    const none = summary({
      new_access: { ...summary().new_access, new_count: 0, has_count: 4, total_count: 4 },
    })
    expect(texts(summaryLines(req(), preview([], { summary: none }), { withNew: true }))[3]).toBe(
      'new: No new data or connections. Sales Ops can already reach everything it uses; 1 memory area can’t be checked',
    )
    const unknown = summary({ new_access: { ...summary().new_access, new_count: null } })
    expect(
      texts(summaryLines(req(), preview([], { summary: unknown }), { withNew: true }))[3],
    ).toBe('new: Couldn’t be checked.')
  })

  it('without the preview, falls back to what the list row knows', () => {
    const lines = summaryLines(req(), undefined)
    expect(texts(lines)).toEqual([
      'who: 3 people besides Dana in Sales Ops, and anyone added later',
    ])
    const open = summaryLines(
      req(false, {
        reach: { tables_mode: 'all', connections_mode: 'all' },
        owner_name: 'Hugo Lindqvist',
      }),
      undefined,
    )
    expect(texts(open)[1]).toBe(
      'scope: All of Hugo’s data and connections. Grows with Hugo’s access.',
    )
  })

  it('uses names, never a pronoun', () => {
    const lines = summaryLines(
      req(false, { owner_name: undefined }),
      preview([], {
        severity_reasons: ['open_data'],
        summary: summary({
          new_access: { ...summary().new_access, open_ended: true, open_areas: ['data'] },
        }),
      }),
    )
    const all = texts(lines).join(' ').toLowerCase()
    expect(all).not.toMatch(/\b(he|his|she|her)\b/)
    expect(all).toContain('the owner’s')
  })
})

describe('lowHeadline', () => {
  it('says the group gets the agent, and whether anything is attached', () => {
    const empty = summary({ new_access: { ...summary().new_access, total_count: 0, new_count: 0 } })
    expect(lowHeadline(empty, 'Sales')).toBe('Sales gets the agent · nothing attached yet')
    const attached = summary({
      new_access: { ...summary().new_access, total_count: 2, new_count: 0 },
    })
    expect(lowHeadline(attached, 'Sales')).toBe('Sales gets the agent · no new data or connections')
  })
})

describe('lowSentence', () => {
  it('says what they already have, under whose logins, and what cannot be checked', () => {
    const s = summary({
      who: { people: 4, group_name: 'Deal Desk', is_everyone: false },
      new_access: { ...summary().new_access, new_count: 0, has_count: 6, total_count: 6 },
    })
    expect(lowSentence(s, 'Dana')).toBe(
      '4 people besides Dana. They already have all 6 things it uses, under their own logins. Read-only. 1 memory area can’t be checked.',
    )
  })

  it('says "No one besides <owner>" when nobody else is in the group', () => {
    const s = summary({ who: { people: 0, group_name: 'Deal Desk', is_everyone: false } })
    expect(lowSentence(s, 'Dana')).toMatch(/^No one besides Dana\./)
    expect(lowSentence(s, 'Dana')).not.toContain('0 people')
  })

  it('does not claim own logins when a shared login is involved, nor read-only when it writes', () => {
    const s = summary({
      whose_login: {
        owner_connections: [],
        each_person: true,
        shared_connections: ['Slack'],
        known: true,
      },
      can_change: ['X · y'],
      new_access: { ...summary().new_access, new_count: 0, total_count: 2, memory_count: 0 },
    })
    expect(lowSentence(s)).toBe('3 people. They already have all 2 things it uses.')
  })
})

describe('the new list', () => {
  const tracker = item({ type: 'connection', id: 'c1', name: 'Tracker', acts_as_owner: true })
  const zeta = item({ id: 'z', name: 'Zeta' })
  const alpha = item({ id: 'a', name: 'Alpha' })
  const memory = item({ type: 'memory_domain', id: 'm', name: 'Notes', group_has: null })
  const held = item({ id: 'h', name: 'Held', group_has: true })

  it('lists only what is new, risky first then alphabetical, memory left out', () => {
    const p = preview([zeta, memory, held, tracker, alpha])
    const t = tier2(p, 'Sales Ops')
    expect(t.heading).toBe('New for Sales Ops')
    expect(t.countLabel).toBe('5')
    expect(t.items.map((i) => i.name)).toEqual(['Tracker', 'Alpha', 'Zeta'])
    expect(t.count).toBe(5)
  })

  it('lists everything it reaches for an open-ended request', () => {
    const p = preview([zeta, held, alpha], {
      is_everyone: true,
      summary: summary({
        new_access: { ...summary().new_access, new_count: null, total_count: 60, open_ended: true },
      }),
    })
    const t = tier2(p, 'Everyone')
    expect(t.heading).toBe('What Everyone could reach')
    expect(t.countLabel).toBe('60 today')
    expect(t.items.map((i) => i.name)).toEqual(['Alpha', 'Held', 'Zeta'])
    expect(t.count).toBe(60)
    expect(t.unlisted).toBe(57)
  })

  it('splits the rest into already theirs and can’t be checked', () => {
    const p = preview([zeta, memory, held, tracker])
    expect(alreadyTheirs(p).map((i) => i.name)).toEqual(['Held'])
    expect(uncheckedItems(p).map((i) => i.name)).toEqual(['Notes'])
    const everyone = preview([zeta, memory], { is_everyone: true })
    expect(uncheckedItems(everyone).map((i) => i.name)).toEqual(['Notes'])
  })
})

describe('itemMeta', () => {
  it('puts risk words first, then whose login and the tools', () => {
    const m = itemMeta(
      item({
        type: 'connection',
        acts_as_owner: true,
        detail: '2 read tools',
        uses_own_login_today: true,
      }),
      'Dana',
    )
    expect(m.risks).toEqual([{ text: 'As Dana', change: false }])
    expect(m.text).toBe('2 read tools · they use it today as themselves')
    expect(
      itemMeta(item({ type: 'connection', detail: '1 read tool', shared_login: true }), 'Dana')
        .text,
    ).toBe('1 read tool · shared login')
    expect(itemMeta(item({ can_change_data: true, type: 'connection' }), 'Dana').risks).toEqual([
      { text: 'Changes data', change: true },
    ])
  })

  it('counts the tables and makes the count always expandable', () => {
    const tables = ['c', 'a', 'b', 'd', 'e']
    const many = itemMeta(item({ tables, table_count: 5 }), 'Dana').tables!
    expect(many).toEqual({
      label: '5 tables',
      names: ['a', 'b', 'c', 'd', 'e'],
      expandable: true,
    })
    const few = itemMeta(item({ tables: ['x', 'y', 'z'], table_count: 3 }), 'Dana').tables!
    expect(few).toMatchObject({ label: '3 tables', expandable: true })
    expect(itemMeta(item({ tables: ['x'], table_count: 1 }), 'Dana').tables!.label).toBe('1 table')
  })

  it('sorts table names naturally', () => {
    const m = itemMeta(item({ tables: ['t10', 't2', 't1'], table_count: 3 }), 'Dana').tables!
    expect(m.names).toEqual(['t1', 't2', 't10'])
  })
})

describe('type groups', () => {
  const rows = [
    item({ type: 'skill', id: 's1', name: 'SQL' }),
    item({ type: 'collection', id: 'k1', name: 'Policies' }),
    item({ id: 'p1', name: 'Zeta data' }),
    item({ type: 'table', id: 't1', name: 'Alpha table' }),
    item({ type: 'connection', id: 'c1', name: 'Tracker' }),
    item({ type: 'connection', id: 'c2', name: 'Risky', acts_as_owner: true }),
  ]

  it('orders the types Connections, Data, Collections, Memory, Skills; risky first, then A–Z', () => {
    const groups = groupItems(rows)
    expect(groups.map((g) => g.label)).toEqual(['Connections', 'Data', 'Collections', 'Skills'])
    expect(groups[0]!.items.map((i) => i.name)).toEqual(['Risky', 'Tracker'])
    expect(groups[1]!.items.map((i) => i.name)).toEqual(['Alpha table', 'Zeta data'])
  })

  it('says what the list holds only when it has two types or more', () => {
    expect(composition(groupItems(rows))).toBe('2 connections · 2 data · 1 collection · 1 skill')
    expect(composition(groupItems(rows.slice(0, 1)))).toBeNull()
  })
})

describe('confirmWord', () => {
  it('is everyone for Everyone, otherwise the group name', () => {
    expect(confirmWord({ group: 'Everyone', is_everyone: true })).toBe('everyone')
    expect(confirmWord({ group: 'Pricing Council', is_everyone: false })).toBe('Pricing Council')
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
    expect(agoText(60_000)).toBe('just now')
    expect(agoText(3 * 3_600_000)).toBe('3 hours ago')
    expect(agoText(3_600_000)).toBe('1 hour ago')
    expect(agoText(3 * 86_400_000)).toBe('3 days ago')
    expect(agoText(86_400_000)).toBe('1 day ago')
  })
})
