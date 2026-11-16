import { describe, expect, it } from 'vitest'
import type { DayGroup, DayItem } from './dayModel'
import { columnOrder, columnReordered } from './homeLayout'
import { upkeepLinks, upNextRows } from './UpNext'

const now = new Date('2026-11-16T09:00:00Z')
const action = { label: 'Open', href: '/inbox' }

function inbox(id: string, kind: string, targetType: string | null = null): DayItem {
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
      target_id: null,
      created_at: '2026-11-16T08:00:00Z',
    },
  } as unknown as DayItem
}

function meeting(id: string, start: string): DayItem {
  return { kind: 'meeting', id, title: id, action, start } as unknown as DayItem
}

function task(id: string): DayItem {
  return {
    kind: 'task',
    id,
    title: id,
    action,
    status: 'started',
    stage: 'in_progress',
  } as unknown as DayItem
}

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

describe('Up next order', () => {
  it('leads with findings, then meetings ahead, then the rest of what needs you, then tasks', () => {
    const { rows, workspace } = upNextRows({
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
    expect(rows.map((row) => row.item.id)).toEqual(['finding', 'later', 'decision', 'task'])
    expect(rows.map((row) => row.lane)).toEqual(['needs', 'meetings', 'needs', 'tasks'])
    expect(workspace.map((item) => item.id)).toEqual(['queue'])
  })

  it('folds repeated admin upkeep of one kind into one link', () => {
    const links = upkeepLinks([
      inbox('a', 'admin_queue', 'store_submissions'),
      inbox('b', 'admin_queue', 'store_submissions'),
      inbox('c', 'admin_queue', 'proposals'),
    ])
    expect(links.map((link) => link.label)).toEqual(['2 store submissions to review', 'c'])
  })
})

describe('Column order', () => {
  it('keeps Done for you between numbers and artifacts until moved, and keeps a moved order', () => {
    expect(columnOrder({ sections: {}, today: {} })).toEqual(['numbers', 'done', 'pickup'])
    const moved = columnReordered({ sections: {}, today: {}, order: ['needs'] }, [
      'pickup',
      'numbers',
      'done',
    ])
    expect(columnOrder(moved)).toEqual(['pickup', 'numbers', 'done'])
    expect(moved.order).toContain('needs')
  })
})
