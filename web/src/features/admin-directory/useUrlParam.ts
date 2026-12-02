import { useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback } from 'react'
import { stringifySearch } from '../../searchParams'

export function useUrlParam(param: string): [string | null, (next: string | null) => void] {
  const router = useRouter()
  const routed = useRouterState({
    select: (state) => String((state.location.search as Record<string, unknown>)[param] ?? ''),
  })
  const value = routed.trim() !== '' ? routed.trim() : null
  const set = useCallback(
    (next: string | null) => {
      const { pathname, search: current, hash } = router.state.location
      const query: Record<string, unknown> = { ...current }
      if (next === null) delete query[param]
      else query[param] = next
      void router.navigate({
        href: `${pathname}${stringifySearch(query)}${hash ? `#${hash}` : ''}`,
        replace: true,
        resetScroll: false,
      })
    },
    [router, param],
  )
  return [value, set]
}
