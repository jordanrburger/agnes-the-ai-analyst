import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { appMenuApi } from './api'
import { APP_MENU_KEY } from './model'

export const useAppMenuList = (api: ApiClient, enabled = true) => {
  const client = useMemo(() => appMenuApi(api), [api])
  return useQuery({
    queryKey: APP_MENU_KEY,
    queryFn: () => client.list(),
    enabled,
    retry: false,
  })
}
