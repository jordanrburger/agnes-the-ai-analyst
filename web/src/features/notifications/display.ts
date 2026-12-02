import { useState } from 'react'
import type { NotificationItem } from './api'
import { activityAt, DAY_GROUPS, dayGroup } from './format'
import {
  backlogQueue,
  isBacklog,
  isQueueItem,
  namedQueueTitle,
  kindLabel,
  QUEUE_GROUP_LABELS,
} from './kinds'
import type { InboxTab } from './inboxSearch'
import type { InboxGroup } from './InboxList'

export type InboxOrdering = 'newest' | 'oldest'
export type InboxGrouping = 'sections' | 'none' | 'day' | 'type'

export interface InboxDisplay {
  ordering: InboxOrdering
  grouping: InboxGrouping
  unreadFirst: boolean
}

export function defaultInboxDisplay(tab: InboxTab): InboxDisplay {
  return {
    ordering: 'newest',
    grouping: tab === 'updates' ? 'day' : 'sections',
    unreadFirst: false,
  }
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

const LEGACY_STORAGE_KEY = 'agnes.inbox.display'

function storageKey(tab: InboxTab): string {
  return `${LEGACY_STORAGE_KEY}.${tab}`
}

export function groupingsFor(tab: InboxTab) {
  return tab === 'updates' ? GROUPINGS.filter((g) => g.value !== 'sections') : GROUPINGS
}

export function parseInboxDisplay(value: unknown, tab: InboxTab = 'needs_you'): InboxDisplay {
  const fallback = defaultInboxDisplay(tab)
  if (!value || typeof value !== 'object') return fallback
  const raw = value as { ordering?: unknown; grouping?: unknown; unreadFirst?: unknown }
  return {
    ordering: ORDERINGS.find((o) => o.value === raw.ordering)?.value ?? fallback.ordering,
    grouping: groupingsFor(tab).find((g) => g.value === raw.grouping)?.value ?? fallback.grouping,
    unreadFirst: raw.unreadFirst === true,
  }
}

function readInboxDisplay(tab: InboxTab): InboxDisplay {
  try {
    const own = window.localStorage.getItem(storageKey(tab))
    if (own) return parseInboxDisplay(JSON.parse(own), tab)
    const legacy = tab === 'needs_you' ? window.localStorage.getItem(LEGACY_STORAGE_KEY) : null
    if (legacy) {
      const migrated = parseInboxDisplay(JSON.parse(legacy), tab)
      window.localStorage.setItem(storageKey(tab), JSON.stringify(migrated))
      window.localStorage.removeItem(LEGACY_STORAGE_KEY)
      return migrated
    }
    return defaultInboxDisplay(tab)
  } catch {
    return defaultInboxDisplay(tab)
  }
}

export function useInboxDisplay(tab: InboxTab): [InboxDisplay, (next: InboxDisplay) => void] {
  const [displays, setDisplays] = useState<Partial<Record<InboxTab, InboxDisplay>>>({})
  const display = displays[tab] ?? readInboxDisplay(tab)
  return [
    display,
    (next) => {
      setDisplays((current) => ({ ...current, [tab]: next }))
      try {
        window.localStorage.setItem(storageKey(tab), JSON.stringify(next))
      } catch {
        return
      }
    },
  ]
}

export function isDefaultInboxDisplay(display: InboxDisplay, tab: InboxTab): boolean {
  const base = defaultInboxDisplay(tab)
  return (
    display.ordering === base.ordering &&
    display.grouping === base.grouping &&
    display.unreadFirst === base.unreadFirst
  )
}

function sortRows(
  rows: NotificationItem[],
  display: InboxDisplay,
  isNew: (item: NotificationItem) => boolean,
  held?: { id: string; at: string },
): NotificationItem[] {
  const activity = (item: NotificationItem) =>
    held && item.id === held.id ? held.at : activityAt(item)
  const direction = display.ordering === 'oldest' ? 1 : -1
  return [...rows].sort((a, b) => {
    if (display.unreadFirst) {
      const unread = Number(isNew(b)) - Number(isNew(a))
      if (unread !== 0) return unread
    }
    const at = activity(a).localeCompare(activity(b))
    return at !== 0 ? at * direction : a.id.localeCompare(b.id)
  })
}

export const FOR_YOU = 'For you'
export const FROM_AGENTS = 'From your agents'
export const NEEDS_FIXING = 'Needs fixing'

const queueLabel = (queue: string, rows: readonly NotificationItem[]): string =>
  rows.map(namedQueueTitle).find((title) => title !== null) ?? QUEUE_GROUP_LABELS[queue] ?? queue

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
  const rest = sorted.filter((item) => !queued.includes(item))
  const others = rest.filter((item) => !item.upkeep)
  const fixing = rest.filter((item) => item.upkeep)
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
  if (fixing.length > 0) groups.push({ key: 'needs-fixing', label: NEEDS_FIXING, rows: fixing })
  queues.forEach((queue) => {
    const rows = queued.filter((item) => !isBacklog(item) && item.target_type === queue)
    groups.push({
      key: queue,
      label: `${NEEDS_FIXING} · ${queueLabel(queue, rows)}`,
      rows,
      backlog: backlogs.get(queue),
    })
  })
  return groups
}

export function groupRows(
  rows: NotificationItem[],
  display: InboxDisplay,
  isNew: (item: NotificationItem) => boolean,
  now: Date,
  options: {
    sections: boolean
    held?: { id: string; at: string }
    /** An open agent flag's severity: puts flags in their own section, those that block the close first,
     * then those that need a decision, as on Home. */
    severity?: (item: NotificationItem) => 'blocks' | 'decide' | null | undefined
  } = { sections: false },
): InboxGroup[] {
  const ordered = sortRows(rows, display, isNew, options.held)
  if (ordered.length === 0) return []
  const rank = (item: NotificationItem) => {
    const level = options.severity?.(item)
    return level === 'blocks' ? 0 : level === 'decide' ? 1 : 2
  }
  // An open flag that blocks the close comes first however the list is grouped or ordered, then one that
  // needs a decision.
  const sorted = options.severity ? [...ordered].sort((a, b) => rank(a) - rank(b)) : ordered
  if (display.grouping === 'sections') {
    const flagged = options.severity
      ? sorted.filter((item) => item.kind === 'agent_flag' && !item.upkeep)
      : []
    const rest = sorted.filter((item) => !flagged.includes(item))
    const base: InboxGroup[] = rest.length
      ? options.sections
        ? sectionGroups(rest, display)
        : [{ key: 'all', label: flagged.length ? FOR_YOU : null, rows: rest }]
      : []
    if (!flagged.length) return base
    const agents: InboxGroup = { key: 'from-agents', label: FROM_AGENTS, rows: flagged }
    return flagged.some((item) => rank(item) === 0) ? [agents, ...base] : [...base, agents]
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
