import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export function useLoginOptions(api: ApiClient, next: string, error: string) {
  return useQuery({
    queryKey: ['login-options', next, error],
    queryFn: () =>
      unwrap(api.GET('/api/auth/login-options', { params: { query: { next, error } } })),
    placeholderData: keepPreviousData,
  })
}
