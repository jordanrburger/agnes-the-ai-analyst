import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { currentIdentity } from '../../api/identityChange'
import { artifactsFiltersApi, KEYS } from './api'
import { ARTIFACT_DISPLAY_STORAGE_KEY, pagedListQuery } from './state'
import type { ListQuery } from './types'

const FRESH_MS = 30_000

function usesDefaultGrouping(): boolean {
  try {
    const display = JSON.parse(localStorage.getItem(ARTIFACT_DISPLAY_STORAGE_KEY) || 'null')
    return !display?.group || display.group === 'none'
  } catch {
    return false
  }
}

function options(api: ReturnType<typeof artifactsFiltersApi>, query: ListQuery, identity: string) {
  return {
    queryKey: [...KEYS.all, 'dashboard-first-page', identity, query],
    queryFn: ({ signal }: { signal: AbortSignal }) => api.prepareList(query, identity, signal),
    retry: false as const,
    staleTime: FRESH_MS,
    gcTime: FRESH_MS,
  }
}

export function prepareArtifactsFirstPage(
  client: QueryClient,
  api: ApiClient,
  identity: string,
  spaceReader: boolean,
) {
  if (currentIdentity() !== identity || !usesDefaultGrouping()) return
  const query = pagedListQuery({}, spaceReader)
  const current = client.getQueryState(KEYS.list(query))
  const staleTime = client.getDefaultOptions().queries?.staleTime
  if (
    current?.fetchStatus === 'fetching' ||
    (current?.status === 'success' &&
      !current.isInvalidated &&
      typeof staleTime === 'number' &&
      Date.now() - current.dataUpdatedAt < staleTime)
  )
    return
  return client.prefetchQuery(options(artifactsFiltersApi(api), query, identity))
}

export async function takePreparedArtifactsFirstPage(
  client: QueryClient,
  api: ReturnType<typeof artifactsFiltersApi>,
  query: ListQuery,
) {
  const identity = currentIdentity()
  if (!identity || !usesDefaultGrouping()) return
  const prepared = options(api, query, identity)
  const state = client.getQueryState(prepared.queryKey)
  if (
    !state ||
    state.isInvalidated ||
    (state.fetchStatus !== 'fetching' &&
      (state.status !== 'success' || Date.now() - state.dataUpdatedAt >= FRESH_MS))
  )
    return
  try {
    const page = await client.fetchQuery(prepared)
    if (currentIdentity() === identity) return page
  } catch {
    return
  } finally {
    client.removeQueries({ queryKey: prepared.queryKey, exact: true })
  }
}
