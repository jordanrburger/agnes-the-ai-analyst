import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { currentBrand } from '../../brand'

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

export function signInName(options: { instance_name: string } | undefined) {
  return options?.instance_name || currentBrand().full
}

export function useSignInBrand(api: ApiClient) {
  const options = useLoginOptions(api, '', '')
  return {
    pending: options.isPending,
    name: signInName(options.data),
    logoSvg: options.data?.logo_svg ?? '',
    otherWays: !options.data || options.data.providers.length > 1,
  }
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
