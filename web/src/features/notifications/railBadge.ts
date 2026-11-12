import { useSyncExternalStore } from 'react'
import { pluralize } from '../../patterns/pluralize'

export interface BellCounts {
  needs_you: number
  needs_you_new: number
  updates_unread: number
  agents_need_you?: number | null
  admin_signals?: number | null
}

export interface RailBell {
  needs_you: number
  needs_you_new: boolean
  updates_unread: boolean
  label: string
}

interface RailUnread {
  sync: (counts: BellCounts, doc: Document) => void
  hold?: (held: boolean) => void
}

function railUnread(doc: Document): RailUnread | undefined {
  const view = doc.defaultView as (Window & { AgnesRailUnread?: RailUnread }) | null
  return view?.AgnesRailUnread
}

const listeners = new Set<() => void>()
let live: RailBell | null = null

const capped = (n: number) => (n < 100 ? String(n) : '99+')

function bellLabel(needsYou: number, fresh: number, unread: number): string {
  const parts: string[] = []
  if (needsYou > 0) {
    parts.push(`${capped(needsYou)} need you`)
    if (fresh > 0) parts.push(`${capped(fresh)} new`)
  }
  if (unread > 0) parts.push(pluralize(unread, 'unread update'))
  return parts.length ? `Inbox — ${parts.join(', ')}` : 'Inbox'
}

function railBell(counts: BellCounts, doc: Document = document): RailBell {
  const waiting = doc.documentElement.hasAttribute('data-agents-inbox-next')
    ? (counts.agents_need_you ?? 0) + (counts.admin_signals ?? 0)
    : 0
  const needsYou = (counts.needs_you || 0) + waiting
  const fresh = counts.needs_you_new || 0
  const unread = counts.updates_unread || 0
  return {
    needs_you: needsYou,
    needs_you_new: fresh > 0,
    updates_unread: unread > 0,
    label: bellLabel(needsYou, fresh, unread),
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

export function useRailBell(initial: RailBell): RailBell {
  return useSyncExternalStore(subscribe, () => live ?? initial)
}

export function syncRailBadge(counts: BellCounts, doc: Document = document): void {
  live = railBell(counts, doc)
  for (const listener of listeners) listener()
  railUnread(doc)?.sync(counts, doc)
}

export function holdRailBadgeRefresh(held: boolean, doc: Document = document): void {
  railUnread(doc)?.hold?.(held)
}
