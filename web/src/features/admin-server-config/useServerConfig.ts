import { hashKey, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import type { RestartState, SettingsChange, SettingValue } from '../../patterns/settingsParts'
import { useCanEdit } from './access'
import { valueOf } from './connections/shared'
import {
  GOOGLE_GROUP_SOURCE_QUERY_KEY,
  OVERVIEW_QUERY_KEY,
  patchFor,
  serverConfigApi,
  SETTINGS_QUERY_KEY,
  type SettingsResponse,
} from './api'
import { locator, pendingChanges, savedMessage, toItems } from './model'

export function useServerConfig(api: ApiClient) {
  const client = useMemo(() => serverConfigApi(api), [api])
  const queryClient = useQueryClient()
  const canEdit = useCanEdit(api)
  const settings = useQuery({ queryKey: SETTINGS_QUERY_KEY, queryFn: client.settings })
  const overview = useQuery({ queryKey: OVERVIEW_QUERY_KEY, queryFn: client.overview })

  const refresh = async () => {
    const refetched = await queryClient
      .invalidateQueries({ queryKey: SETTINGS_QUERY_KEY }, { throwOnError: true })
      .then(
        () => true,
        () => false,
      )
    const state = queryClient.getQueryState<SettingsResponse>(SETTINGS_QUERY_KEY)
    const fresh =
      refetched && state?.fetchStatus === 'idle' && !state.isInvalidated ? state.data : undefined
    const skipped = new Set([hashKey(SETTINGS_QUERY_KEY)])
    if (!fresh || valueOf(fresh, 'features.google_group_source') !== true)
      skipped.add(hashKey(GOOGLE_GROUP_SOURCE_QUERY_KEY))
    await queryClient.invalidateQueries({
      queryKey: ['server-config'],
      predicate: (q) => !skipped.has(q.queryHash),
    })
  }

  const save = async (changes: SettingsChange[], confirmations: string[]): Promise<string> => {
    const data = settings.data
    if (!data) throw new Error('Settings are still loading.')
    const result = await client.save(patchFor(changes, locator(data)), confirmations)
    await refresh()
    return [savedMessage(changes.length, result), ...(result.warnings ?? [])].join(' ')
  }

  const importValues = async (
    values: Record<string, SettingValue>,
    confirmations: string[],
  ): Promise<string> => {
    const data = settings.data
    if (!data) throw new Error('Settings are still loading.')
    const items = new Map(toItems(data).map((i) => [i.key, i]))
    const changes = Object.entries(values).flatMap(([key, after]) => {
      const item = items.get(key)
      return item ? [{ item, before: item.value, after, reset: false }] : []
    })
    return save(changes, confirmations)
  }

  const restart = (data: SettingsResponse): RestartState => {
    const state = overview.data?.restart
    return {
      pending: pendingChanges(data, overview.data),
      canRestart: !!state?.can_restart,
      reason: state?.reason,
      onRestart: state?.can_restart
        ? async () => {
            const targets = [...new Set(state.pending.flatMap((p) => p.targets ?? []))]
            const message = await client.restart(targets)
            await refresh()
            return message
          }
        : undefined,
    }
  }

  return { client, settings, overview, canEdit, save, importValues, restart }
}
