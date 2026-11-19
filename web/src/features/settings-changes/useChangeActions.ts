import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import {
  AGENT_DELETED_MESSAGE,
  SCHEDULES_CHANGED_MESSAGE,
  tellParent,
} from '../agent-conversation/model'
import { refreshAbout } from '../agent-panel-compact/useSettingsSave'
import { reloadRail } from '../chat/railBridge'
import { toast } from '../../patterns/toast'
import { changeErrorText, type SettingsChange, type SettingsChangesClient } from './api'

type Action = 'undo' | 'confirm' | 'decline'

const DONE: Record<Action, string> = {
  undo: 'Change undone.',
  confirm: 'Change applied.',
  decline: 'Change declined. Nothing was changed.',
}

const DELETE_ACTION_LABEL = 'Delete the agent'

const deletesAgent = (row: SettingsChange) =>
  row.status === 'applied' &&
  row.changes.some((change) => change.field === 'lifecycle' && change.after === DELETE_ACTION_LABEL)

const refreshAgent = (queryClient: QueryClient, agentId: string) => {
  void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
  void queryClient.invalidateQueries({ queryKey: ['agent-instructions', agentId] })
  void queryClient.invalidateQueries({ queryKey: ['agent-reach', agentId] })
  void refreshAbout(queryClient, agentId)
  reloadRail()
  tellParent({ type: SCHEDULES_CHANGED_MESSAGE, agentId })
}

export function useSettingsChange(client: SettingsChangesClient, id: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['settings-changes', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
  const appliedAgent = query.data?.status === 'applied' ? query.data.agent_id : null
  useEffect(() => {
    if (appliedAgent) refreshAgent(queryClient, appliedAgent)
  }, [appliedAgent, queryClient])
  const act = useMutation({
    mutationFn: (action: Action) => client[action](id),
    onSuccess: (row: SettingsChange, action) => {
      if (deletesAgent(row)) tellParent({ type: AGENT_DELETED_MESSAGE, agentId: row.agent_id })
      queryClient.setQueryData(['settings-changes', id], row)
      toast.success(DONE[action])
    },
    onError: (error: unknown) => toast.error(changeErrorText(error)),
    onSettled: (row) => {
      void queryClient.invalidateQueries({ queryKey: ['settings-changes', id] })
      if (row) refreshAgent(queryClient, row.agent_id)
    },
  })
  return { query, act }
}
