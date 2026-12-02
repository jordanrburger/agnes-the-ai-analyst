import { describe, expect, it } from 'vitest'
import type { ConnectionSource } from '../my-connections/api'
import type { AgentIndexRow } from '../agents-list/model'
import type { AdminSignal, InboxItem } from './api'
import {
  agentGroup,
  canJoin,
  connectionGroup,
  dueLabel,
  inboxNeedItem,
  needsYouGroup,
  needsYouMore,
  upcomingItems,
  type DayItem,
} from './dayModel'

const source = (over: Partial<ConnectionSource>) =>
  ({ id: 'x', name: 'X', offered: true, ...over }) as ConnectionSource

const href = (s: ConnectionSource) => `/connect/${s.id}`

describe('connectionGroup', () => {
  it('asks to connect an offered source, and says when the instance has none', () => {
    const calendar = source({
      id: 'cal',
      catalog_slug: 'google-calendar',
      display_name: 'Google Calendar',
    })
    expect(connectionGroup('meeting', [calendar], href)).toMatchObject({
      kind: 'meeting',
      state: 'not-connected',
      source: { id: 'cal', name: 'Google Calendar', connectHref: '/connect/cal' },
      items: [],
    })
    const hidden = source({ id: 'lin', catalog_slug: 'linear', offered: false })
    expect(connectionGroup('task', [hidden], href)).toMatchObject({
      state: 'not-offered',
      source: { name: 'Linear' },
    })
    expect(connectionGroup('meeting', [], href).state).toBe('not-offered')
    expect(connectionGroup('task', undefined, href).state).toBe('loading')
    expect(connectionGroup('task', null, href).state).toBe('error')
  })

  it('is ready with no rows once connected, and asks to reconnect when sign-in ended', () => {
    const linear = source({ id: 'lin', catalog_slug: 'linear', has_secret: true })
    expect(connectionGroup('task', [linear], href)).toMatchObject({ state: 'ready', items: [] })
    const expired = source({ id: 'lin', catalog_slug: 'linear', attention: 'sign_in_again' })
    expect(connectionGroup('task', [expired], href).state).toBe('expired')
  })
})

describe('agentGroup', () => {
  it('reports loading, failure and ready from the agents and schedules it needs', () => {
    expect(agentGroup({ agents: undefined, schedules: [], connections: null }).state).toBe(
      'loading',
    )
    expect(agentGroup({ agents: null, schedules: [], connections: null }).state).toBe('error')
    const ready = agentGroup({ agents: [], schedules: [], connections: null })
    expect(ready).toMatchObject({ state: 'ready', items: [] })
  })
})

describe('dueLabel', () => {
  const now = new Date(2026, 9, 21, 9)
  it.each([
    { id: 'yesterday', due: new Date(2026, 9, 20, 12).toISOString(), expected: 'Overdue' },
    { id: 'today', due: new Date(2026, 9, 21, 17).toISOString(), expected: 'Due today' },
    { id: 'tomorrow', due: new Date(2026, 9, 22, 17).toISOString(), expected: 'Due tomorrow' },
    { id: 'no due date', due: null, expected: null },
  ])('says when a task is due in words: $id', ({ due, expected }) => {
    expect(dueLabel(due, now)).toBe(expected)
  })
})

describe('needsYouGroup', () => {
  const inbox = (id: string, at: string, over: Partial<InboxItem> = {}) =>
    ({
      id,
      kind: 'artifact_access_request',
      title: `Request ${id}`,
      reason: 'Someone asked for access',
      created_at: at,
      needs_you: true,
      resolved_by_you: false,
      ...over,
    }) as InboxItem
  const signal = {
    key: 'sync_failures',
    title: 'Sync failures',
    blurb: '2 tables failed',
    count: 2,
    failed: false,
    href: '/admin/tables',
    severity: 'error',
    zone: 'needs_fixing',
  } as AdminSignal
  const asking = {
    id: 'a1',
    name: 'Invoice lookup',
    status: 'ready',
    asking: 1,
    attention: 1,
    failed: false,
    stuck: false,
    running: false,
    updated_at: '2026-10-21T07:00:00Z',
    ownership: { kind: 'own', owner_active: true },
  } as unknown as AgentIndexRow

  it('puts workspace problems first, then everything else newest first, with Inbox rows opening in Inbox', () => {
    const group = needsYouGroup({
      agents: [asking],
      schedules: [],
      connections: [],
      inbox: [
        inbox('n1', '2026-10-21T08:00:00Z'),
        inbox('n2', '2026-10-20T08:00:00Z'),
        inbox('n3', '2026-10-21T09:00:00Z', { needs_you: false }),
      ],
      signals: [signal, { ...signal, key: 'store_lint', count: 0 }],
    })
    expect(group.items.map((i) => i.id)).toEqual([
      'signal:sync_failures',
      'inbox:n1',
      'agent:a1',
      'inbox:n2',
    ])
    expect(group.counts).toEqual({ agent: 1, inbox: 2, signal: 1 })
    expect(group.items[1]?.action).toEqual({ label: 'Review', href: '/inbox?item=n1' })
    expect(group.items[0]?.action).toEqual({ label: 'Review', href: '/admin/tables' })
  })

  it('says where the rows that did not fit are', () => {
    const group = needsYouGroup({
      agents: [],
      schedules: [],
      connections: [],
      inbox: ['1', '2', '3', '4', '5', '6'].map((id) => inbox(id, `2026-10-2${id}T08:00:00Z`)),
    })
    expect(needsYouMore(group.counts, group.items.slice(0, 4))).toEqual([
      { label: '2 more in Inbox', href: '/inbox' },
    ])
    expect(needsYouMore(group.counts, group.items.slice(0, 4), 9)).toEqual([
      { label: '5 more in Inbox', href: '/inbox' },
    ])
  })

  it('keeps Inbox and admin rows when agents fail to load, including agent task problems', () => {
    const group = needsYouGroup({
      agents: null,
      schedules: [],
      connections: [],
      inbox: [
        inbox('n1', '2026-10-21T08:00:00Z'),
        inbox('n2', '2026-10-21T09:00:00Z', { kind: 'agent_task_failed' }),
      ],
      signals: [signal],
    })
    expect(group.agentsFailed).toBe(true)
    expect(group.items.map((i) => i.id)).toEqual(['signal:sync_failures', 'inbox:n2', 'inbox:n1'])
  })

  it('waits for the Inbox before showing the list', () => {
    expect(needsYouGroup({ agents: [], schedules: [], connections: [] }).state).toBe('loading')
  })
})

describe('meetings', () => {
  const now = new Date('2026-10-22T10:00:00Z')
  const meeting = (id: string, start: string, end?: string, join = true): DayItem => ({
    kind: 'meeting',
    id,
    start,
    end,
    title: id,
    action: { label: 'Open', href: `#${id}` },
    join: join ? { label: 'Join', href: '#join' } : undefined,
    source: { id: 'cal', name: 'Google Calendar' },
  })

  it('offers Join only for the meeting on now or starting within ten minutes', () => {
    const on = meeting('on', '2026-10-22T09:45:00Z', '2026-10-22T10:15:00Z')
    const soon = meeting('soon', '2026-10-22T10:08:00Z', '2026-10-22T10:30:00Z')
    const later = meeting('later', '2026-10-22T10:30:00Z', '2026-10-22T11:00:00Z')
    const room = meeting('room', '2026-10-22T09:50:00Z', '2026-10-22T10:20:00Z', false)
    const check = (item: DayItem) => item.kind === 'meeting' && canJoin(item, now)
    expect([on, soon, later, room].map(check)).toEqual([true, true, false, false])
  })

  it('drops meetings that already ended today', () => {
    const items = [
      meeting('done', '2026-10-22T08:00:00Z', '2026-10-22T09:00:00Z'),
      meeting('on', '2026-10-22T09:45:00Z', '2026-10-22T10:15:00Z'),
      meeting('open-ended', '2026-10-22T09:00:00Z'),
      meeting('next', '2026-10-22T13:00:00Z', '2026-10-22T14:00:00Z'),
    ]
    expect(upcomingItems(items, now).map((item) => item.id)).toEqual(['on', 'next'])
  })
})

describe('titles', () => {
  const base = {
    id: 'i1',
    kind: 'metric_owner',
    reason: 'Review',
    created_at: '2026-10-21T07:00:00Z',
  }
  it.each([
    { title: 'Campaign Roi Readout', expected: 'Campaign ROI Readout' },
    { title: 'q3 kpi and Mrr', expected: 'Q3 KPI and MRR' },
    { title: 'McKinsey Roadmap', expected: 'McKinsey Roadmap' },
  ])('keeps business acronyms upper case in Needs you titles: $title', ({ title, expected }) => {
    expect(inboxNeedItem({ ...base, title } as InboxItem).title).toBe(expected)
  })
})
