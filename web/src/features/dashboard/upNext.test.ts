import { describe, expect, it } from 'vitest'
import type { DayGroup, DayItem } from './dayModel'
import { columnOrder, columnReordered, isDefaultLayout } from './homeLayout'
import { adminOnly, triage, upkeepLinks } from './UpNext'

const now = new Date('2026-11-16T09:00:00Z')
const action = { label: 'Open', href: '/inbox' }

function inbox(
  id: string,
  kind: string,
  targetType: string | null = null,
  targetId: string | null = null,
): DayItem {
  return {
    kind: 'inbox',
    id,
    at: '2026-11-16T08:00:00Z',
    title: id,
    action,
    item: {
      id,
      kind,
      title: id,
      body: null,
      url: '/inbox',
      target_type: targetType,
      target_id: targetId,
      created_at: '2026-11-16T08:00:00Z',
    },
  } as unknown as DayItem
}

function meeting(id: string, start: string): DayItem {
  return { kind: 'meeting', id, title: id, action, start } as unknown as DayItem
}

function task(id: string, status = 'in_progress'): DayItem {
  return {
    kind: 'task',
    id,
    title: id,
    action,
    status,
    stage: status,
  } as unknown as DayItem
}

function agent(
  id: string,
  label: string,
  flags: { stuck?: boolean; failed?: boolean } = {},
): DayItem {
  return {
    kind: 'agent',
    id,
    at: '2026-11-16T08:00:00Z',
    title: id,
    action: { label, href: '/agents' },
    agent: { id, stuck: !!flags.stuck, failed: !!flags.failed },
  } as unknown as DayItem
}

function due(id: string, date: string): DayItem {
  return { ...(task(id, 'todo') as object), due: date } as unknown as DayItem
}

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

describe('Home triage', () => {
  it('puts an agent asking you a question ahead of decisions that have waited for weeks', () => {
    const old = inbox('old-decision', 'artifact_access_request', 'artifact_access_request', 'r-1')
    const aged = {
      ...old,
      at: '2026-10-20T08:00:00Z',
    } as DayItem
    const tiers = triage({
      needs: group('agent', [
        aged,
        inbox('fresh-decision', 'artifact_access_request', 'artifact_access_request', 'r-2'),
        agent('asking', 'Answer', { stuck: true }),
      ]),
      now,
      isAdmin: false,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['asking', 'fresh-decision', 'old-decision'])
    expect(tiers.upkeep).toEqual([])
  })

  it('splits what waits on you, today, and workspace upkeep', () => {
    const tiers = triage({
      needs: group('agent', [
        inbox('decision', 'decision_request_routed'),
        inbox('finding', 'monitoring_finding'),
        inbox('queue', 'admin_queue', 'store_submissions'),
      ]),
      meetings: group('meeting', [
        meeting('past', '2026-11-16T07:00:00Z'),
        meeting('later', '2026-11-16T13:00:00Z'),
      ]),
      tasks: group('task', [
        due('overdue', '2026-11-14'),
        due('friday', '2026-11-20'),
        due('next-week', '2026-11-24'),
      ]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['finding', 'decision'])
    expect(tiers.today.map((item) => item.id)).toEqual(['later', 'overdue'])
    expect(tiers.later.map((item) => item.id)).toEqual(['friday'])
    expect(tiers.upkeep.map((item) => item.id)).toEqual(['queue'])
  })

  it('keeps tasks out of what waits on you, and leaves blocked, undated and distant tasks to Linear', () => {
    const tiers = triage({
      needs: group('agent', [inbox('report', 'knowledge_report')]),
      tasks: group('task', [
        task('blocked', 'blocked'),
        task('undated'),
        due('next-month', '2026-12-20'),
      ]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['report'])
    expect(tiers.today).toEqual([])
    expect(tiers.later).toEqual([])
  })

  it('folds repeated admin upkeep of one kind into one link', () => {
    const links = upkeepLinks([
      inbox('a', 'admin_queue', 'store_submissions'),
      inbox('b', 'admin_queue', 'store_submissions'),
      inbox('c', 'admin_queue', 'proposals'),
    ])
    expect(links.map((link) => link.key)).toEqual(['store_submissions', 'c'])
  })
})

describe('What waits on you', () => {
  it('leaves a failed or slow run to Done for you only when its timeline shows that run', () => {
    const needs = group('agent', [
      agent('failed', 'See why', { failed: true }),
      agent('slow', 'Check', { stuck: true }),
      agent('retry', 'Retry', { failed: true }),
      agent('expired', 'Reconnect'),
      agent('blocked', 'Allow tool'),
    ])
    const inDone = new Set(['failed', 'slow', 'retry', 'expired'])
    expect(triage({ needs, now, inDone }).needs.map((item) => item.id)).toEqual([
      'expired',
      'blocked',
    ])
    expect(triage({ needs, now }).needs.map((item) => item.id)).toEqual([
      'failed',
      'slow',
      'retry',
      'expired',
      'blocked',
    ])
  })

  it('spares a member an agent that has only run too long, which only an admin can stop', () => {
    const needs = group('agent', [agent('emea', 'Check', { stuck: true })])
    expect(triage({ needs, now, isAdmin: false }).needs).toEqual([])
    expect(triage({ needs, now }).needs.map((item) => item.id)).toEqual(['emea'])
  })

  it('shows workspace upkeep to admins only', () => {
    const needs = group('agent', [inbox('queue', 'admin_queue', 'proposals')])
    expect(triage({ needs, now, isAdmin: false }).upkeep).toEqual([])
    expect(triage({ needs, now, isAdmin: false }).needs).toEqual([])
    expect(triage({ needs, now }).upkeep.map((item) => item.id)).toEqual(['queue'])
  })

  it('asks an admin only for fixes a member cannot make', () => {
    expect(adminOnly(agent('a', 'Allow tool'), false)).toBe(true)
    expect(adminOnly(agent('a', 'Allow tool'), true)).toBe(false)
    expect(adminOnly(agent('a', 'Reconnect'), false)).toBe(false)
  })
})

describe('Column order', () => {
  it('leads with numbers, then Done for you, artifacts and workspace upkeep until moved, and keeps a moved order', () => {
    expect(columnOrder({ sections: {}, today: {} })).toEqual([
      'numbers',
      'done',
      'pickup',
      'triage',
    ])
    const moved = columnReordered({ sections: {}, today: {}, order: ['needs'] }, [
      'pickup',
      'numbers',
      'triage',
      'done',
    ])
    expect(columnOrder(moved)).toEqual(['pickup', 'numbers', 'triage', 'done'])
    expect(moved.order).toEqual(['needs'])
  })

  it('keeps a one-column order the person set, even when nothing else changed', () => {
    const moved = columnReordered({ sections: {}, today: {} }, ['done', 'numbers'])
    expect(isDefaultLayout(moved)).toBe(false)
  })

  it('counts dragging back to the usual order as the default again', () => {
    const moved = columnReordered({ sections: {}, today: {}, column: ['done', 'numbers'] }, [
      'numbers',
      'done',
    ])
    expect(moved.column).toBeUndefined()
    expect(isDefaultLayout(moved)).toBe(true)
  })
})
