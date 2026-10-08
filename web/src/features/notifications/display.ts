import { useState } from 'react'
import type { NotificationItem } from './api'
import { activityAt, DAY_GROUPS, dayGroup } from './format'
import { backlogQueue, isBacklog, isQueueItem, kindLabel, QUEUE_GROUP_LABELS } from './kinds'
import type { InboxGroup } from './InboxList'

export type InboxOrdering = 'newest' | 'oldest'
export type InboxGrouping = 'sections' | 'none' | 'day' | 'type'

export interface InboxDisplay {
  ordering: InboxOrdering
  grouping: InboxGrouping
  unreadFirst: boolean
}

export const DEFAULT_INBOX_DISPLAY: InboxDisplay = {
  ordering: 'newest',
  grouping: 'sections',
  unreadFirst: false,
}

export const ORDERINGS: { value: InboxOrdering; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
]

export const GROUPINGS: { value: InboxGrouping; label: string }[] = [
  { value: 'sections', label: 'Sections' },
  { value: 'day', label: 'Day' },
  { value: 'type', label: 'Type' },
  { value: 'none', label: 'No grouping' },
]

const STORAGE_KEY = 'agnes.inbox.display'

export function parseInboxDisplay(value: unknown): InboxDisplay {
  if (!value || typeof value !== 'object') return DEFAULT_INBOX_DISPLAY
  const raw = value as { ordering?: unknown; grouping?: unknown; unreadFirst?: unknown }
  return {
    ordering: ORDERINGS.find((o) => o.value === raw.ordering)?.value ?? 'newest',
    grouping: GROUPINGS.find((g) => g.value === raw.grouping)?.value ?? 'sections',
    unreadFirst: raw.unreadFirst === true,
  }
}

function readInboxDisplay(): InboxDisplay {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return raw ? parseInboxDisplay(JSON.parse(raw)) : DEFAULT_INBOX_DISPLAY
  } catch {
    return DEFAULT_INBOX_DISPLAY
  }
}

export function useInboxDisplay(): [InboxDisplay, (next: InboxDisplay) => void] {
  const [display, setDisplay] = useState(readInboxDisplay)
  return [
    display,
    (next) => {
      setDisplay(next)
      try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
      } catch {
        return
      }
    },
  ]
}

export function isDefaultInboxDisplay(display: InboxDisplay): boolean {
  return (
    display.ordering === DEFAULT_INBOX_DISPLAY.ordering &&
    display.grouping === DEFAULT_INBOX_DISPLAY.grouping &&
    display.unreadFirst === DEFAULT_INBOX_DISPLAY.unreadFirst
  )
}

function sortRows(
  rows: NotificationItem[],
  display: InboxDisplay,
  isNew: (item: NotificationItem) => boolean,
): NotificationItem[] {
  const direction = display.ordering === 'oldest' ? 1 : -1
  return [...rows].sort((a, b) => {
    if (display.unreadFirst) {
      const unread = Number(isNew(b)) - Number(isNew(a))
      if (unread !== 0) return unread
    }
    const at = activityAt(a).localeCompare(activityAt(b))
    return at !== 0 ? at * direction : a.id.localeCompare(b.id)
  })
}

export const FOR_YOU = 'For you'

function sectionGroups(sorted: NotificationItem[], display: InboxDisplay): InboxGroup[] {
  const backlogs = new Map<string, NotificationItem>()
  sorted.filter(isBacklog).forEach((item) => {
    const queue = backlogQueue(item)
    if (queue && !backlogs.has(queue)) backlogs.set(queue, item)
  })
  const queued = sorted.filter(
    (item) =>
      isQueueItem(item) || (isBacklog(item) && backlogs.get(backlogQueue(item) ?? '') === item),
  )
  const others = sorted.filter((item) => !queued.includes(item))
  const queues: string[] = []
  queued.forEach((item) => {
    const queue = isBacklog(item) ? backlogQueue(item) : item.target_type
    if (queue && !queues.includes(queue)) queues.push(queue)
  })
  const newest = (queue: string) => {
    const own = queued.filter((item) => !isBacklog(item) && item.target_type === queue)
    const pool = own.length > 0 ? own : [backlogs.get(queue)].filter((item) => item !== undefined)
    return pool.map(activityAt).sort().at(-1) ?? ''
  }
  const direction = display.ordering === 'oldest' ? 1 : -1
  queues.sort((a, b) => newest(a).localeCompare(newest(b)) * direction)
  const groups: InboxGroup[] = []
  if (others.length > 0) groups.push({ key: 'for-you', label: FOR_YOU, rows: others })
  queues.forEach((queue) =>
    groups.push({
      key: queue,
      label: QUEUE_GROUP_LABELS[queue] ?? queue,
      rows: queued.filter((item) => !isBacklog(item) && item.target_type === queue),
      backlog: backlogs.get(queue),
    }),
  )
  return groups
}

export function groupRows(
  rows: NotificationItem[],
  display: InboxDisplay,
  isNew: (item: NotificationItem) => boolean,
  now: Date,
  options: { sections: boolean } = { sections: false },
): InboxGroup[] {
  const sorted = sortRows(rows, display, isNew)
  if (sorted.length === 0) return []
  if (display.grouping === 'sections') {
    return options.sections
      ? sectionGroups(sorted, display)
      : [{ key: 'all', label: null, rows: sorted }]
  }
  if (display.grouping === 'day') {
    const days = display.ordering === 'oldest' ? [...DAY_GROUPS].reverse() : DAY_GROUPS
    return days
      .map((label) => ({
        key: label,
        label,
        rows: sorted.filter((item) => dayGroup(activityAt(item), now) === label),
      }))
      .filter((group) => group.rows.length > 0)
  }
  if (display.grouping === 'type') {
    const labels: string[] = []
    sorted.forEach((item) => {
      const label = kindLabel(item)
      if (!labels.includes(label)) labels.push(label)
    })
    return labels.map((label) => ({
      key: label,
      label,
      rows: sorted.filter((item) => kindLabel(item) === label),
    }))
  }
  return [{ key: 'all', label: null, rows: sorted }]
}
