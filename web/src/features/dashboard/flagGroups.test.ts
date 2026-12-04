import { describe, expect, it } from 'vitest'
import type { AgentFlag } from '../notifications/panels/agentFlagModel'
import type { DayItem } from './dayModel'
import { entryCount, groupWaiting, monthLabel } from './flagGroups'

const flag = (id: string, over: Partial<AgentFlag> = {}): AgentFlag =>
  ({
    id,
    title: `Flag ${id}`,
    agent: { id: 'close', name: 'Close agent' },
    report: 'close',
    report_label: 'Month-end close',
    period: '2026-11',
    entity: `CO-${id}`,
    entity_label: `Company ${id}`,
    link: `/apps/view/fin?tab=closing&entity=CO-${id}`,
    ...over,
  }) as AgentFlag

const row = (id: string): DayItem =>
  ({
    kind: 'inbox',
    id: `inbox:${id}`,
    at: '2026-12-02T10:00:00Z',
    title: `Flag ${id}`,
    item: { id: `n-${id}`, kind: 'agent_flag', target_id: id },
    action: { label: 'Open', href: '/inbox' },
  }) as unknown as DayItem

describe('groupWaiting', () => {
  it('folds one agent’s per-company flags for a report and month into one group, where its first flag was', () => {
    const flags = new Map([
      ['a', flag('a', { blocks_close: true })],
      ['b', flag('b')],
    ])
    const other = { kind: 'task', id: 'task:1' } as unknown as DayItem
    const entries = groupWaiting([row('a'), other, row('b')], flags)
    expect(entries.map((e) => e.kind)).toEqual(['group', 'item'])
    const group = entries[0]?.kind === 'group' ? entries[0].group : null
    expect(group?.title).toBe('Month-end close · November 2026')
    expect(group?.blockers).toBe(1)
    expect(group?.href).toBe('/apps/view/fin?tab=closing')
    expect(entryCount(entries)).toBe(3)
  })

  it('puts findings about one statement line and flags without a company under From your agents', () => {
    const flags = new Map([
      ['a', flag('a', { entity: null, entity_label: null })],
      ['b', flag('b', { line: 'Net result', report: 'income_statement' })],
      ['c', flag('c', { line: 'Net result', report: 'income_statement' })],
    ])
    const other = { kind: 'task', id: 'task:1' } as unknown as DayItem
    const entries = groupWaiting([other, row('a'), row('b'), row('c')], flags)
    expect(entries.map((e) => e.kind)).toEqual(['item', 'agents'])
    expect(entries[1]?.kind === 'agents' ? entries[1].agents.items.length : 0).toBe(3)
    expect(entryCount(entries)).toBe(4)
  })

  it('makes a close card for one blocked company on its own', () => {
    const flags = new Map([['a', flag('a', { blocks_close: true })]])
    const entries = groupWaiting([row('a')], flags)
    expect(entries.map((e) => e.kind)).toEqual(['group'])
    expect(entries[0]?.kind === 'group' ? entries[0].group.blockers : 0).toBe(1)
  })

  it('makes one close card when two agents flag the same close', () => {
    const flags = new Map([
      ['a', flag('a', { blocks_close: true })],
      ['b', flag('b', { agent: { id: 'review', name: 'Close review' } as AgentFlag['agent'] })],
    ])
    const entries = groupWaiting([row('a'), row('b')], flags)
    expect(entries.map((e) => e.kind)).toEqual(['group'])
    expect(entries[0]?.kind === 'group' ? entries[0].group.items.length : 0).toBe(2)
  })

  it('keeps the same report in two apps on separate cards and counts each blocked company once', () => {
    const flags = new Map([
      ['a', flag('a', { blocks_close: true, entity: 'CO-x' })],
      [
        'b',
        flag('b', {
          blocks_close: true,
          entity: 'CO-x',
          agent: { id: 'review', name: 'Close review' } as AgentFlag['agent'],
        }),
      ],
      ['c', flag('c', { link: '/apps/view/fin-us?tab=closing&entity=CO-c' })],
      ['d', flag('d', { link: null })],
    ])
    const entries = groupWaiting([row('a'), row('b'), row('c'), row('d')], flags)
    const groups = entries.flatMap((e) => (e.kind === 'group' ? [e.group] : []))
    expect(groups.map((g) => [g.app, g.items.length, g.blockers])).toEqual([
      ['fin', 2, 1],
      ['fin-us', 1, 0],
      [null, 1, 0],
    ])
  })

  it('files a blocker under the app that shows it, not the app its button opens', () => {
    const flags = new Map([
      [
        'a',
        flag('a', {
          blocks_close: true,
          action: { label: 'Fix', link: '/apps/view/entries?entity=CO-a' },
        } as Partial<AgentFlag>),
      ],
      ['b', flag('b')],
    ])
    const entries = groupWaiting([row('a'), row('b')], flags)
    const groups = entries.flatMap((e) => (e.kind === 'group' ? [e.group] : []))
    expect(groups.map((g) => [g.app, g.items.length, g.href])).toEqual([
      ['fin', 2, '/apps/view/fin?tab=closing'],
    ])
  })

  it('shows a flag with a broken app link instead of failing', () => {
    const flags = new Map([
      ['a', flag('a', { line: 'Net result', link: '/apps/view/%E0%A4%A?x=1' })],
      ['b', flag('b', { link: '/apps/view/%E0%A4%A?entity=CO-b' })],
    ])
    const entries = groupWaiting([row('a'), row('b')], flags)
    expect(entries.map((e) => e.kind)).toEqual(['agents', 'group'])
    expect(entries[1]?.kind === 'group' ? entries[1].group.app : 'x').toBeNull()
  })

  it('names the app the flags point into and the report and month for its progress', () => {
    const flags = new Map([
      ['a', flag('a')],
      ['b', flag('b')],
    ])
    const [entry] = groupWaiting([row('a'), row('b')], flags)
    const group = entry?.kind === 'group' ? entry.group : null
    expect(
      group && [group.app, group.report, group.period, group.heading, group.hrefLabel],
    ).toEqual(['fin', 'close', '2026-11', 'November month-end close', 'Open the month-end close'])
  })
})

describe('monthLabel', () => {
  it('reads YYYY-MM as a month', () => {
    expect(monthLabel('2026-11')).toBe('November 2026')
    expect(monthLabel('Q4')).toBeNull()
  })
})
