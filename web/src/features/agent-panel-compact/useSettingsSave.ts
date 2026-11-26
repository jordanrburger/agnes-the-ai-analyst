import { type QueryClient, useMutation, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { forgetAgentDetail } from '../agents-list/agentQueries'
import { APPROVAL_LEVEL_QUERY_KEY, isWithinLimit } from '../me-profile/approvalLevelOptions'
import type { AgentSettings, CompactPanelApi, SettingField } from './api'

export const settingsKey = (agentId: string) => ['agent-panel-settings', agentId]

export const refreshAbout = (queryClient: QueryClient, agentId: string) => {
  forgetAgentDetail(queryClient, agentId)
  return queryClient.invalidateQueries({ queryKey: settingsKey(agentId) })
}

const SAVED: Record<SettingField, string> = {
  name: 'Name saved',
  role: 'What I do saved',
  instructions: 'Instructions saved',
  asksBefore: 'Asks before saved',
}

const withField = (
  current: AgentSettings,
  field: SettingField,
  from: AgentSettings,
): AgentSettings => ({ ...current, [field]: from[field] })

const restorable = (field: SettingField, before: AgentSettings, saved: AgentSettings) =>
  field !== 'asksBefore' ||
  isWithinLimit(before.asksBefore?.level, saved.asksBefore?.limit ?? before.asksBefore?.limit)

interface Write {
  field: SettingField
  value: AgentSettings
}

export function useSettingsSave(api: CompactPanelApi, agentId: string, onRestored: () => void) {
  const queryClient = useQueryClient()
  const key = settingsKey(agentId)
  const scope = { id: `agent-panel-settings-${agentId}` }
  const write = ({ field, value }: Write) => api.saveSetting(agentId, field, value)
  const settled = (field: SettingField, saved: AgentSettings) => {
    queryClient.setQueryData<AgentSettings>(key, (current) =>
      current ? withField(current, field, saved) : saved,
    )
    void queryClient.invalidateQueries({ queryKey: ['agent-instructions', agentId] })
    if (field === 'asksBefore')
      void queryClient.invalidateQueries({ queryKey: APPROVAL_LEVEL_QUERY_KEY })
    if (field === 'name' || field === 'role')
      void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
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
        action:
          before && restorable(field, before, saved)
            ? { label: 'Undo', onClick: () => restore.mutate({ field, value: before }) }
            : undefined,
      })
    },
    onError: (error) => toast(humanError(error), 'error'),
    meta: { errorShownInline: true },
  })
  return (field: SettingField, value: AgentSettings) => save.mutateAsync({ field, value })
}
