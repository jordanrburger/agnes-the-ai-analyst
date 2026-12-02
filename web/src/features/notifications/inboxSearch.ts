export type InboxTab = 'needs_you' | 'updates'

export interface InboxSearch {
  tab?: InboxTab
  item?: string
  type?: string
  find?: string
  people_q?: string
  from?: 'admin'
}

const MAX_TYPE = 400
export const MAX_FIND = 200

export function validateInboxSearch(raw: Record<string, unknown>): InboxSearch {
  const search: InboxSearch = {}
  if (raw.tab === 'needs_you' || raw.tab === 'updates') search.tab = raw.tab
  if (typeof raw.item === 'string' && raw.item.length > 0 && raw.item.length <= 200)
    search.item = raw.item
  if (typeof raw.type === 'string' && raw.type.length > 0 && raw.type.length <= MAX_TYPE)
    search.type = raw.type
  if (typeof raw.find === 'string' && raw.find.length > 0 && raw.find.length <= MAX_FIND)
    search.find = raw.find
  if (typeof raw.people_q === 'string' && raw.people_q.trim() !== '' && raw.people_q.length <= 200)
    search.people_q = raw.people_q
  if (raw.from === 'admin') search.from = 'admin'
  return search
}

export function typesOf(search: InboxSearch): string[] {
  return (search.type ?? '')
    .split(',')
    .map((value) => value.trim())
    .filter(Boolean)
}

export function withTypes(search: InboxSearch, types: readonly string[]): InboxSearch {
  const next: InboxSearch = { ...search }
  delete next.type
  if (types.length) next.type = types.join(',')
  return next
}
