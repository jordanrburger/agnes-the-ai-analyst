import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useAfterFrame } from '../../afterFrame'
import { navPinsApi } from './api'
import { NAV_PINS_KEY } from './model'
import type { NavPinList } from './types'

export function useNavPins(enabled: boolean) {
  const { api } = useRouteContext({ from: '__root__' })
  const after = useAfterFrame(2)
  return useQuery<NavPinList>({
    queryKey: NAV_PINS_KEY,
    enabled: enabled && after,
    staleTime: 60_000,
    retry: false,
    queryFn: () => navPinsApi(api).list(),
    meta: { errorShownInline: true },
  })
}

export function useRefreshNavPins() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: NAV_PINS_KEY })
}
