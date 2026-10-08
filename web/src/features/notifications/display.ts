import { useState } from 'react'
import type { NotificationItem } from './api'
import { activityAt, DAY_GROUPS, dayGroup } from './format'
import { kindStyle } from './kinds'
import type { InboxGroup } from './InboxList'

export type InboxOrdering = 'newest' | 'oldest'
export type InboxGrouping = 'none' | 'day' | 'type'

export interface InboxDisplay {
  ordering: InboxOrdering
  grouping: InboxGrouping
  unreadFirst: boolean
}

export const DEFAULT_INBOX_DISPLAY: InboxDisplay = {
  ordering: 'newest',
  grouping: 'none',
  unreadFirst: false,
}

export const ORDERINGS: { value: InboxOrdering; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
]

export const GROUPINGS: { value: InboxGrouping; label: string }[] = [
  { value: 'none', label: 'No grouping' },
  { value: 'day', label: 'Day' },
  { value: 'type', label: 'Type' },
]

const STORAGE_KEY = 'agnes.inbox.display'

export function parseInboxDisplay(value: unknown): InboxDisplay {
  if (!value || typeof value !== 'object') return DEFAULT_INBOX_DISPLAY
  const raw = value as { ordering?: unknown; grouping?: unknown; unreadFirst?: unknown }
  return {
    ordering: ORDERINGS.find((o) => o.value === raw.ordering)?.value ?? 'newest',
    grouping: GROUPINGS.find((g) => g.value === raw.grouping)?.value ?? 'none',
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

export function groupRows(
  rows: NotificationItem[],
  display: InboxDisplay,
  isNew: (item: NotificationItem) => boolean,
  now: Date,
): InboxGroup[] {
  const sorted = sortRows(rows, display, isNew)
  if (sorted.length === 0) return []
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
      const label = kindStyle(item.kind).label
      if (!labels.includes(label)) labels.push(label)
    })
    return labels.map((label) => ({
      key: label,
      label,
      rows: sorted.filter((item) => kindStyle(item.kind).label === label),
    }))
  }
  return [{ key: 'all', label: null, rows: sorted }]
}
