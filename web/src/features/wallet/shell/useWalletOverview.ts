import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { FailedQuery, QueryLike } from '../../../patterns'
import type { ApiClient } from '../api/client'
import { overviewApi, overviewKeys, type WalletOverview } from '../api/overview'

export function useWalletApi(): ApiClient {
  return useRouteContext({ from: '__root__' }).api
}

export function useWalletOverview(): QueryLike<WalletOverview> & FailedQuery {
  const api = useWalletApi()
  const client = useMemo(() => overviewApi(api), [api])
  const query = useQuery({ queryKey: overviewKeys.all, queryFn: client.get })
  return {
    data: query.data,
    isPending: query.isPending,
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
  }
}
