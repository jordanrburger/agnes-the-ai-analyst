export interface BellCounts {
  needs_you: number
  needs_you_new: number
  updates_unread: number
  agents_need_you?: number | null
  admin_signals?: number | null
}

interface RailUnread {
  sync: (counts: BellCounts, doc: Document) => void
  hold?: (held: boolean) => void
}

function railUnread(doc: Document): RailUnread | undefined {
  const view = doc.defaultView as (Window & { AgnesRailUnread?: RailUnread }) | null
  return view?.AgnesRailUnread
}

export function syncRailBadge(counts: BellCounts, doc: Document = document): void {
  railUnread(doc)?.sync(counts, doc)
}

export function holdRailBadgeRefresh(held: boolean, doc: Document = document): void {
  railUnread(doc)?.hold?.(held)
}
