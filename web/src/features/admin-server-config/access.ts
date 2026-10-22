import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { SettingsResponse } from './api'

export const ACCESS_QUERY_KEY = ['server-config', 'access'] as const

export const READ_ONLY_REASON =
  'Only a super admin changes the server configuration. You can read it here.'

export async function loadCanEdit(api: ApiClient): Promise<boolean> {
  try {
    const [me, health] = await Promise.all([
      unwrap(api.GET('/api/me')) as Promise<{ is_super_admin?: unknown }>,
      unwrap(api.GET('/api/health')) as Promise<{ super_admin?: unknown }>,
    ])
    return health.super_admin !== 'on' || me.is_super_admin === true
  } catch {
    return true
  }
}

export function useCanEdit(api: ApiClient): boolean {
  const access = useQuery({
    queryKey: ACCESS_QUERY_KEY,
    queryFn: () => loadCanEdit(api),
    staleTime: 60_000,
  })
  return access.data ?? true
}

export function lockSettings(data: SettingsResponse): SettingsResponse {
  return {
    ...data,
    settings: data.settings.map((setting) =>
      setting.locked ? setting : { ...setting, locked: true, lock_reason: READ_ONLY_REASON },
    ),
  }
}
