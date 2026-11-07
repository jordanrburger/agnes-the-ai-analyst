import { useMutation, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import type { AgentSettings, CompactPanelApi, SettingsPatch } from './api'

export const settingsKey = (agentId: string) => ['agent-panel-settings', agentId]

const SAVED: Record<'instructions' | 'tokenCap', string> = {
  instructions: 'Instructions saved',
  tokenCap: 'Monthly token cap saved',
}

const patchOf = (field: keyof AgentSettings, settings: AgentSettings): SettingsPatch =>
  field === 'instructions'
    ? { instructions: settings.instructions }
    : { token_budget_monthly: settings.tokenCap }

export function useSettingsSave(api: CompactPanelApi, agentId: string, onRestored: () => void) {
  const queryClient = useQueryClient()
  const store = (next: AgentSettings) => {
    queryClient.setQueryData(settingsKey(agentId), next)
    void queryClient.invalidateQueries({ queryKey: ['agent-instructions', agentId] })
  }
  const restore = useMutation({
    mutationFn: (patch: SettingsPatch) => api.saveSettings(agentId, patch),
    onSuccess: (next) => {
      store(next)
      onRestored()
      toast('Change undone', 'success')
    },
    onError: (error) => toast(humanError(error), 'error'),
    meta: { errorShownInline: true },
  })
  const save = useMutation({
    mutationFn: ({ field, value }: { field: keyof AgentSettings; value: AgentSettings }) =>
      api.saveSettings(agentId, patchOf(field, value)),
    onSuccess: (next, { field }) => {
      const before = queryClient.getQueryData<AgentSettings>(settingsKey(agentId))
      store(next)
      toast(SAVED[field], 'success', {
        action: before
          ? { label: 'Undo', onClick: () => restore.mutate(patchOf(field, before)) }
          : undefined,
      })
    },
    onError: (error) => toast(humanError(error), 'error'),
    meta: { errorShownInline: true },
  })
  return (field: keyof AgentSettings, value: AgentSettings) => save.mutateAsync({ field, value })
}
