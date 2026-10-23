import { describe, expect, it } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import type { HomePin, InboxItem } from './api'
import { briefVisit, dayKey } from './briefVisit'
import { briefWindow, morningBrief } from './morningBrief'

const NOW = new Date('2026-10-22T08:30:00Z')
const SINCE = new Date('2026-10-21T18:00:00Z')

const schedule = (id: string, status: string, finished: string, summary?: string): ScheduleRow =>
  ({
    id,
    agent_id: `agent-${id}`,
    name: `Agent ${id}`,
    last_run: { id: `run-${id}`, status, finished_at: finished, summary, needs_attention: false },
    last_success:
      status === 'succeeded'
        ? { id: `run-${id}`, status, finished_at: finished, summary, needs_attention: false }
        : null,
  }) as unknown as ScheduleRow

const update = (id: string, kind: string, title: string, created: string): InboxItem =>
  ({
    id,
    kind,
    title,
    created_at: created,
    needs_you: false,
    read_at: null,
    reason: '',
    resolved_by_you: false,
  }) as InboxItem

const pin = (
  id: string,
  label: string,
  row: unknown[],
  refreshed = '2026-10-22T06:30:00Z',
): HomePin =>
  ({
    id,
    artifact_id: 'a',
    query_name: id,
    query_description: label,
    position: 0,
    available: true,
    last_value: {
      name: id,
      mode: 'viewer',
      columns: ['value', 'previous', 'good'],
      rows: [row],
      row_count: 1,
      truncated: false,
      refreshed_at: refreshed,
    },
  }) as HomePin

describe('morning brief', () => {
  it('sums up agents, a notable outcome, the biggest move, updates and what needs you', () => {
    const items = morningBrief({
      since: SINCE,
      now: NOW,
      schedules: [
        schedule(
          'a',
          'succeeded',
          '2026-10-22T06:00:00Z',
          'Revenue grew 12% to €1.2M. Details follow.',
        ),
        schedule('b', 'succeeded', '2026-10-22T05:00:00Z', 'Checked 40 accounts.'),
        schedule('c', 'failed', '2026-10-22T04:00:00Z'),
        schedule('old', 'succeeded', '2026-10-20T04:00:00Z', 'Old news 5%.'),
      ],
      pins: [pin('p1', 'Pipeline', [130, 100, 'up'])],
      updates: [
        update(
          'u1',
          'artifact_share',
          'Dana shared Q3 board deck with you',
          '2026-10-22T07:00:00Z',
        ),
      ],
      needs: 3,
    })
    expect(items.map((i) => i.text)).toEqual([
      '2 agents finished, 1 failed',
      'Agent a: Revenue grew 12% to €1.2M',
      'pipeline up 30%',
      'Dana shared Q3 board deck with you',
      '3 things need you',
    ])
    expect(items[0]).toMatchObject({ href: '/agents?open=agent-c&run=run-c', tone: 'bad' })
    expect(items[1]!.href).toBe('/agents?open=agent-a&run=run-a')
    expect(items[3]!.href).toBe('/inbox?tab=updates&item=u1')
    expect(items[4]).toMatchObject({ href: '#home-needs-you', kind: 'flag' })
  })

  it('keeps five lines at most and always keeps what needs you last', () => {
    const items = morningBrief({
      since: SINCE,
      now: NOW,
      schedules: [schedule('a', 'succeeded', '2026-10-22T06:00:00Z', 'Revenue grew 12%.')],
      pins: [pin('p1', 'Pipeline', [130, 100, 'up'])],
      updates: [
        update('u1', 'artifact_share', 'One', '2026-10-22T07:00:00Z'),
        update('u2', 'artifact_share', 'Two', '2026-10-22T07:10:00Z'),
        update('u3', 'artifact_watch', 'Deck changed', '2026-10-22T07:20:00Z'),
        update('u4', 'memory_capture', 'Remembered', '2026-10-22T07:30:00Z'),
      ],
      needs: 1,
    })
    expect(items).toHaveLength(5)
    expect(items.map((i) => i.id)).toEqual([
      'agents',
      'outcome:a',
      'number:p1',
      'updates:shared',
      'needs',
    ])
  })

  it('counts updates when several came in and says only the failure when nothing finished', () => {
    const items = morningBrief({
      since: SINCE,
      now: NOW,
      schedules: [
        schedule('c', 'failed', '2026-10-22T04:00:00Z'),
        schedule('d', 'error', '2026-10-22T03:00:00Z'),
      ],
      updates: [
        update('u1', 'artifact_watch', 'A', '2026-10-22T07:00:00Z'),
        update('u2', 'artifact_watch', 'B', '2026-10-22T07:10:00Z'),
        update('u3', 'artifact_watch', 'Before', '2026-10-21T07:10:00Z'),
      ],
    })
    expect(items.map((i) => [i.text, i.href])).toEqual([
      ['2 agents failed', '/agents'],
      ['2 artifacts you watch changed', '/inbox?tab=updates'],
    ])
  })

  it('is empty after a quiet night', () => {
    expect(
      morningBrief({
        since: SINCE,
        now: NOW,
        schedules: [schedule('old', 'succeeded', '2026-10-20T04:00:00Z')],
        pins: [pin('p1', 'Pipeline', [130, 100, 'up'], '2026-10-20T06:00:00Z')],
        updates: [],
        needs: 0,
      }),
    ).toEqual([])
  })

  it('leaves what needs you to the one line when nothing else happened', () => {
    expect(morningBrief({ since: SINCE, now: NOW, schedules: [], updates: [], needs: 4 })).toEqual(
      [],
    )
  })
})

describe('brief visit', () => {
  it('opens on the first look of the day, since the last look', () => {
    const visit = briefVisit({ day: '2026-10-21', lastLooked: SINCE.toISOString() }, NOW)
    expect(visit.first).toBe(true)
    expect(visit.since.toISOString()).toBe(SINCE.toISOString())
  })

  it('stays closed on later looks the same day', () => {
    expect(briefVisit({ day: dayKey(NOW), lastLooked: NOW.toISOString() }, NOW).first).toBe(false)
  })

  it('looks back a day on the very first visit and a week at most', () => {
    expect(briefWindow(undefined, NOW).getTime()).toBe(NOW.getTime() - 24 * 3600_000)
    expect(briefWindow('2026-09-01T00:00:00Z', NOW).getTime()).toBe(
      NOW.getTime() - 7 * 24 * 3600_000,
    )
  })
})
