import { describe, expect, it } from 'vitest'
import type { DayGroup, DayItem } from './dayModel'
import { columnOrder, columnReordered } from './homeLayout'
import { triage, upkeepLinks } from './UpNext'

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

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

describe('Home triage', () => {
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

  it('puts what you can act on in place ahead of the rest, and blocked tasks into what needs you', () => {
    const tiers = triage({
      needs: group('agent', [
        inbox('report', 'knowledge_report'),
        inbox('access', 'artifact_access_request', 'artifact_access_request', 'request-1'),
      ]),
      tasks: group('task', [task('blocked', 'blocked'), task('later')]),
      now,
    })
    expect(tiers.needs.map((item) => item.id)).toEqual(['blocked', 'access', 'report'])
    expect(tiers.coming.map((item) => item.id)).toEqual(['later'])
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

describe('Column order', () => {
  it('leads with Done for you, then numbers, what needs you and artifacts until moved, and keeps a moved order', () => {
    expect(columnOrder({ sections: {}, today: {} })).toEqual([
      'done',
      'numbers',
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
})
