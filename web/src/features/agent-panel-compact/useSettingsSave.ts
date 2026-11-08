import { useMutation, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import type { AgentSettings, CompactPanelApi, SettingsPatch } from './api'

export type SettingField = 'instructions' | 'tokenCap'

export const settingsKey = (agentId: string) => ['agent-panel-settings', agentId]

const SAVED: Record<SettingField, string> = {
  instructions: 'Instructions saved',
  tokenCap: 'Monthly token cap saved',
}

const patchOf = (field: SettingField, settings: AgentSettings): SettingsPatch =>
  field === 'instructions'
    ? { instructions: settings.instructions }
    : { token_budget_monthly: settings.tokenCap }

const withField = (
  current: AgentSettings,
  field: SettingField,
  from: AgentSettings,
): AgentSettings =>
  field === 'instructions'
    ? { ...current, instructions: from.instructions }
    : { ...current, tokenCap: from.tokenCap }

interface Write {
  field: SettingField
  value: AgentSettings
}

export function useSettingsSave(api: CompactPanelApi, agentId: string, onRestored: () => void) {
  const queryClient = useQueryClient()
  const key = settingsKey(agentId)
  const scope = { id: `agent-panel-settings-${agentId}` }
  const keep = (field: SettingField, saved: AgentSettings) =>
    queryClient.setQueryData<AgentSettings>(key, (current) =>
      current ? withField(current, field, saved) : saved,
    )
  const write = (variables: Write) =>
    api.saveSettings(agentId, patchOf(variables.field, variables.value))
  const settled = (field: SettingField, saved: AgentSettings) => {
    keep(field, saved)
    void queryClient.invalidateQueries({ queryKey: ['agent-instructions', agentId] })
  }
  const restore = useMutation({
    scope,
    mutationFn: write,
    onSuccess: (saved, { field }) => {
      settled(field, saved)
      onRestored()
      toast('Change undone', 'success')
    },
    onError: (error) => toast(humanError(error), 'error'),
    meta: { errorShownInline: true },
  })
  const save = useMutation({
    scope,
    mutationFn: async (variables: Write) => {
      const before = queryClient.getQueryData<AgentSettings>(key)
      return { saved: await write(variables), before }
    },
    onSuccess: ({ saved, before }, { field }) => {
      settled(field, saved)
      toast(SAVED[field], 'success', {
        action: before
          ? { label: 'Undo', onClick: () => restore.mutate({ field, value: before }) }
          : undefined,
      })
    },
    onError: (error) => toast(humanError(error), 'error'),
    meta: { errorShownInline: true },
  })
  return (field: SettingField, value: AgentSettings) => save.mutateAsync({ field, value })
}
