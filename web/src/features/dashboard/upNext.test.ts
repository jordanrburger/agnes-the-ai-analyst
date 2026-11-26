import { describe, expect, it } from 'vitest'
import type { DayGroup, DayItem } from './dayModel'
import { columnOrder, columnReordered, isDefaultLayout } from './homeLayout'
import { adminOnly, triage, workspaceArea } from './UpNext'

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
  flags: { stuck?: boolean; failed?: boolean; mine?: boolean; adminFix?: boolean } = {},
): DayItem {
  return {
    kind: 'agent',
    id,
    at: '2026-11-16T08:00:00Z',
    title: id,
    action: { label, href: '/agents' },
    adminFix: flags.adminFix,
    agent: { id, stuck: !!flags.stuck, failed: !!flags.failed, mine: flags.mine ?? true },
  } as unknown as DayItem
}

function due(id: string, date: string): DayItem {
  return { ...(task(id, 'todo') as object), due: date } as unknown as DayItem
}

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

describe('Home triage', () => {
  it('puts whoever has waited longest first', () => {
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
    expect(tiers.needs.map((item) => item.id)).toEqual(['old-decision', 'fresh-decision', 'asking'])
    expect(tiers.workspace).toEqual([])
  })

  it('keeps Waiting on you to Agnes items, puts due Linear issues with your tools, and leaves numbers to their cards', () => {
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
    expect(tiers.needs.map((item) => item.id)).toEqual(['decision'])
    expect(tiers.tools.map((item) => item.id)).toEqual(['overdue'])
    expect(tiers.today.map((item) => item.id)).toEqual(['later'])
    expect(tiers.workspace.map((item) => item.id)).toEqual(['queue'])
  })

  it('keeps tasks out of Today, and leaves blocked, undated and later tasks to Linear', () => {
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
  })

  it('gives an admin someone else’s agent fix in the workspace and keeps their own agent with them', () => {
    const tiers = triage({
      needs: group('agent', [
        agent('theirs', 'See why', { mine: false, adminFix: true }),
        agent('other', 'Allow tool', { mine: false }),
        agent('own', 'Raise budget'),
      ]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['other', 'own'])
    expect(tiers.workspace.map((item) => item.id)).toEqual(['theirs'])
  })

  it('files workspace items by area', () => {
    expect(workspaceArea(inbox('a', 'sharepoint_crawl_overdue'))).toBe('data')
    expect(workspaceArea(inbox('b', 'connection_access_request'))).toBe('access')
    expect(workspaceArea(inbox('c', 'admin_queue', 'agent_share_requests'))).toBe('access')
    expect(workspaceArea(inbox('d', 'admin_queue', 'store_submissions'))).toBe('content')
    expect(workspaceArea(agent('e', 'See why', { mine: false, adminFix: true }))).toBe('agents')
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

  it('shows the workspace to admins only', () => {
    const needs = group('agent', [inbox('queue', 'admin_queue', 'proposals')])
    expect(triage({ needs, now, isAdmin: false }).workspace).toEqual([])
    expect(triage({ needs, now, isAdmin: false }).needs).toEqual([])
    expect(triage({ needs, now }).workspace.map((item) => item.id)).toEqual(['queue'])
  })

  it('keeps an admin-only fix in Ask an admin even when Done for you shows the run', () => {
    const needs = group('agent', [agent('cap', 'See why', { failed: true, adminFix: true })])
    const tiers = triage({ needs, now, isAdmin: false, inDone: new Set(['cap']) })
    expect(tiers.adminWait.map((item) => item.id)).toEqual(['cap'])
  })

  it('asks an admin only for fixes a member cannot make', () => {
    expect(adminOnly(agent('a', 'See why', { adminFix: true }), false)).toBe(true)
    expect(adminOnly(agent('a', 'See why', { adminFix: true }), true)).toBe(false)
    expect(adminOnly(agent('a', 'Allow tool'), false)).toBe(false)
  })
})

describe('Column order', () => {
  it('leads with the workspace, then numbers, Done for you and artifacts until moved, and keeps a moved order', () => {
    expect(columnOrder({ sections: {}, today: {} })).toEqual([
      'triage',
      'numbers',
      'done',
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
      'triage',
      'numbers',
      'done',
    ])
    expect(moved.column).toBeUndefined()
    expect(isDefaultLayout(moved)).toBe(true)
  })
})
