import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

function loginOptionsQuery(api: ApiClient, next: string, error: string) {
  return {
    queryKey: ['login-options', next, error],
    queryFn: () =>
      unwrap(api.GET('/api/auth/login-options', { params: { query: { next, error } } })),
  }
}

export function useLoginOptions(api: ApiClient, next: string, error: string) {
  return useQuery(loginOptionsQuery(api, next, error))
}

export function usePasswordLoginOptions(api: ApiClient, next: string, error: string) {
  return useQuery({
    ...loginOptionsQuery(api, next, error),
    placeholderData: (previous, previousQuery) =>
      !error && previous && previousQuery?.queryKey[1] === next
        ? { ...previous, error: null }
        : undefined,
  })
}
