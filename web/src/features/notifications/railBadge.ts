export interface BellCounts {
  needs_you: number
  needs_you_new: number
  updates_unread: number
  agents_need_you?: number | null
  admin_signals?: number | null
}

interface RailUnread {
  sync: (counts: BellCounts, doc: Document) => void
}

export function syncRailBadge(counts: BellCounts, doc: Document = document): void {
  const view = doc.defaultView as (Window & { AgnesRailUnread?: RailUnread }) | null
  view?.AgnesRailUnread?.sync(counts, doc)
}
