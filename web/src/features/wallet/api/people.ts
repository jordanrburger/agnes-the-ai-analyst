import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type PersonRef = components['schemas']['PersonRef']

export const SEARCH_MIN_CHARS = 2

export function searchTerm(q: string): string | null {
  const term = q.trim()
  return term.length >= SEARCH_MIN_CHARS ? term : null
}

export const peopleKeys = {
  search: (q: string) => ['wallet', 'people', q.trim()] as const,
  get: (id: string) => ['wallet', 'person', id] as const,
}

export function peopleApi(api: ApiClient) {
  return {
    search: async (q: string): Promise<PersonRef[]> => {
      const term = searchTerm(q)
      if (!term) return []
      return call(api.GET('/api/v1/wallet/people', { params: { query: { q: term } } }))
    },
    get: (id: string): Promise<PersonRef> =>
      call(
        api.GET('/api/v1/wallet/finance/people/{user_id}', { params: { path: { user_id: id } } }),
      ),
  }
}

export type PeopleApi = ReturnType<typeof peopleApi>
