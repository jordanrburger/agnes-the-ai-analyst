import { call, type ApiClient } from './client'
import { searchTerm, type PersonRef } from './people'

export const fundingUsersKeys = {
  search: (q: string) => ['wallet', 'funding-users', q.trim()] as const,
}

export function fundingUsersApi(api: ApiClient) {
  return {
    search: async (q: string): Promise<PersonRef[]> => {
      const term = searchTerm(q)
      if (!term) return []
      return call(
        api.GET('/api/v1/wallet/finance/funding-users', { params: { query: { q: term } } }),
      )
    },
  }
}

export type FundingUsersApi = ReturnType<typeof fundingUsersApi>
