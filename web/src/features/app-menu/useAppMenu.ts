import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useAfterFrame } from '../../afterFrame'
import { appMenuApi } from './api'
import { APP_MENU_KEY } from './model'
import type { AppMenuList } from './types'

export function useAppMenu(enabled: boolean, waitForFrame = true) {
  const { api } = useRouteContext({ from: '__root__' })
  const after = useAfterFrame(2) || !waitForFrame
  return useQuery<AppMenuList>({
    queryKey: APP_MENU_KEY,
    enabled: enabled && after,
    staleTime: 60_000,
    retry: false,
    queryFn: () => appMenuApi(api).list(),
    meta: { errorShownInline: true },
  })
}

export function useRefreshAppMenu() {
  const queryClient = useQueryClient()
  return () => queryClient.invalidateQueries({ queryKey: APP_MENU_KEY })
}
