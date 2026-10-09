import { describe, expect, it } from 'vitest'
import { activityAt, cappedCount, dayGroup, itemsLabel, shortTime } from './format'
import { kindLabel } from './kinds'

const wednesday = new Date(2026, 9, 7, 15, 0)

describe('dayGroup', () => {
  it('groups by calendar day and week, with weeks starting on Monday', () => {
    expect(dayGroup(new Date(2026, 9, 7, 8).toISOString(), wednesday)).toBe('Today')
    expect(dayGroup(new Date(2026, 9, 6, 23).toISOString(), wednesday)).toBe('Yesterday')
    expect(dayGroup(new Date(2026, 9, 5, 9).toISOString(), wednesday)).toBe('This week')
    expect(dayGroup(new Date(2026, 9, 4, 22).toISOString(), wednesday)).toBe('Last week')
    expect(dayGroup(new Date(2026, 8, 28, 9).toISOString(), wednesday)).toBe('Last week')
    expect(dayGroup(new Date(2026, 8, 27, 9).toISOString(), wednesday)).toBe('Earlier')
  })

  it('puts a handled item at the time it was handled', () => {
    expect(activityAt({ created_at: 'a', resolved_at: 'b' })).toBe('b')
    expect(activityAt({ created_at: 'a', resolved_at: null })).toBe('a')
  })
})

describe('shortTime', () => {
  it('says how long ago in the fewest characters, like a mail list', () => {
    expect(shortTime(new Date(2026, 9, 7, 14, 59, 40).toISOString(), wednesday)).toBe('now')
    expect(shortTime(new Date(2026, 9, 7, 14, 48).toISOString(), wednesday)).toBe('12m')
    expect(shortTime(new Date(2026, 9, 7, 10, 0).toISOString(), wednesday)).toBe('5h')
    expect(shortTime(new Date(2026, 9, 5, 15, 0).toISOString(), wednesday)).toBe('2d')
    expect(shortTime(new Date(2026, 8, 20, 9).toISOString(), wednesday)).toBe('Sep 20')
    expect(shortTime(new Date(2025, 8, 20, 9).toISOString(), wednesday)).toBe('Sep 2025')
  })
})

describe('itemsLabel', () => {
  it('counts up to 99 and then stops', () => {
    expect(itemsLabel(1, false)).toBe('1 item')
    expect(itemsLabel(99, false)).toBe('99 items')
    expect(itemsLabel(100, false)).toBe('99+ items')
    expect(itemsLabel(250, true)).toBe('99+ items')
  })

  it('says there are more when another page exists', () => {
    expect(itemsLabel(40, true)).toBe('40+ items')
  })
})

describe('kindLabel', () => {
  it('names the queue an admin item came from', () => {
    expect(kindLabel({ kind: 'admin_queue', target_type: 'store_submissions' })).toBe(
      'Store submission',
    )
    expect(kindLabel({ kind: 'admin_queue', target_type: 'store_verification' })).toBe(
      'Verification request',
    )
    expect(kindLabel({ kind: 'admin_queue', target_type: 'agent_share_requests' })).toBe(
      'Agent share',
    )
    expect(kindLabel({ kind: 'admin_queue', target_type: 'memory_items' })).toBe('Corporate Memory')
    expect(kindLabel({ kind: 'admin_queue', target_type: 'studio_suggestions' })).toBe(
      'Studio suggestion',
    )
    expect(kindLabel({ kind: 'admin_queue', target_type: 'issue_reports' })).toBe('Issue report')
  })

  it('keeps the generic label for the summary row and for other kinds', () => {
    expect(kindLabel({ kind: 'admin_queue', target_type: 'admin_queue' })).toBe('Admin queue')
    expect(kindLabel({ kind: 'admin_queue', target_type: null })).toBe('Admin queue')
    expect(kindLabel({ kind: 'admin_queue', target_type: 'constructor' })).toBe('Admin queue')
    expect(kindLabel({ kind: 'artifact_mention', target_type: 'memory_items' })).toBe('Mention')
  })
})

describe('cappedCount', () => {
  it('shows the number up to 99 and 99+ beyond', () => {
    expect(cappedCount(7)).toBe('7')
    expect(cappedCount(99)).toBe('99')
    expect(cappedCount(140)).toBe('99+')
  })
})
