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
    expect(tiers.info).toEqual([])
  })

  it('splits what needs you, what is coming up, and workspace upkeep', () => {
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
      tasks: group('task', [task('task')]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['finding', 'decision'])
    expect(tiers.coming.map((item) => item.id)).toEqual(['later', 'task'])
    expect(tiers.info.map((item) => item.id)).toEqual(['queue'])
  })

  it('puts what you can act on in place ahead of the rest, and tasks blocked on others into information', () => {
    const tiers = triage({
      needs: group('agent', [
        inbox('report', 'knowledge_report'),
        inbox('access', 'artifact_access_request', 'artifact_access_request', 'request-1'),
      ]),
      tasks: group('task', [task('blocked', 'blocked'), task('later')]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['access', 'report'])
    expect(tiers.coming.map((item) => item.id)).toEqual(['later'])
    expect(tiers.info.map((item) => item.id)).toEqual(['blocked'])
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

describe('What a member can finish', () => {
  it('moves an agent stuck running out of Needs you for a member, not for an admin', () => {
    const needs = group('agent', [agent('emea', 'Check', { stuck: true })])
    const member = triage({ needs, now, isAdmin: false })
    expect(member.needs).toEqual([])
    expect(member.info.map((item) => item.id)).toEqual(['emea'])
    const admin = triage({ needs, now, isAdmin: true })
    expect(admin.needs.map((item) => item.id)).toEqual(['emea'])
    expect(admin.info).toEqual([])
  })

  it('asks an admin only for fixes a member cannot make', () => {
    expect(adminOnly(agent('a', 'Allow tool'), false)).toBe(true)
    expect(adminOnly(agent('a', 'Allow tool'), true)).toBe(false)
    expect(adminOnly(agent('a', 'Reconnect'), false)).toBe(false)
  })

  it('lists work nobody has touched for a while under For your information', () => {
    const quiet = {
      ...(task('old', 'in_progress') as object),
      updatedAt: '2026-09-01T00:00:00Z',
    } as unknown as DayItem
    const tiers = triage({ needs: group('agent', []), tasks: group('task', [quiet]), now })
    expect(tiers.coming.map((item) => item.id)).not.toContain('old')
    expect(tiers.info.map((item) => item.id)).toEqual(['old'])
  })
})

describe('Column order', () => {
  it('leads with numbers, then Done for you, what needs you and artifacts until moved, and keeps a moved order', () => {
    expect(columnOrder({ sections: {}, today: {} })).toEqual([
      'numbers',
      'done',
      'triage',
      'pickup',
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
