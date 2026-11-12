import { useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, useSyncExternalStore } from 'react'

export function useHiddenSection(prefix: QueryKey, hidden: (failure: unknown) => boolean): boolean {
  const cache = useQueryClient().getQueryCache()
  const key = JSON.stringify(prefix)
  const read = useCallback(
    () =>
      cache
        .findAll({ queryKey: JSON.parse(key) })
        .some((query) => query.state.error != null && hidden(query.state.error)),
    [cache, key, hidden],
  )
  return useSyncExternalStore((notify) => cache.subscribe(notify), read)
}
