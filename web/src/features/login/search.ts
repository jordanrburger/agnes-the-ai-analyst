export type LoginSearch = { next?: string; error?: string; tab?: string }

export function validateLoginSearch(raw: Record<string, unknown>): LoginSearch {
  const search: LoginSearch = {}
  if (typeof raw.next === 'string' && raw.next) search.next = raw.next
  if (typeof raw.error === 'string' && raw.error) search.error = raw.error
  if (typeof raw.tab === 'string' && raw.tab) search.tab = raw.tab
  return search
}
