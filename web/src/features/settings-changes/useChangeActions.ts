import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useAgentConversationHost, type AgentConversationHost } from '../agent-conversation/host'
import { refreshAbout } from '../agent-panel-compact/useSettingsSave'
import { agentReachKey } from '../agents-list/agentQueries'
import { reloadRail } from '../chat/railBridge'
import { APPROVAL_LEVEL_QUERY_KEY } from '../me-profile/approvalLevelOptions'
import { toast } from '../../patterns/toast'
import { changeErrorText, type SettingsChange, type SettingsChangesClient } from './api'
import { changeSummary } from './cardDecisions'

type Action = 'undo' | 'confirm' | 'decline'

const DONE: Record<Action, string> = {
  undo: 'Change undone.',
  confirm: 'Change applied.',
  decline: 'Change declined. Nothing was changed.',
}

const DELETE_ACTION_LABEL = 'Delete the agent'

const refreshedApplied = new Set<string>()

const deletesAgent = (row: SettingsChange) =>
  row.status === 'applied' &&
  row.changes.some((change) => change.field === 'lifecycle' && change.after === DELETE_ACTION_LABEL)

export const refreshAgent = (
  queryClient: QueryClient,
  agentId: string,
  host: AgentConversationHost | null,
) => {
  void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'agents'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
  void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
  void queryClient.invalidateQueries({ queryKey: ['agent-instructions', agentId] })
  void queryClient.invalidateQueries({ queryKey: agentReachKey(agentId) })
  void queryClient.invalidateQueries({ queryKey: APPROVAL_LEVEL_QUERY_KEY })
  void refreshAbout(queryClient, agentId)
  reloadRail()
  host?.onSchedulesChanged(agentId)
}

const isChangedSince = (error: unknown): boolean => {
  const detail = (error as { detail?: unknown } | null)?.detail
  return (
    typeof detail === 'object' &&
    detail !== null &&
    'code' in detail &&
    (detail as { code?: unknown }).code === 'changed_since'
  )
}

export function useSettingsChange(client: SettingsChangesClient, id: string, live = false) {
  const queryClient = useQueryClient()
  const currentHost = useAgentConversationHost()
  const host = useRef(currentHost)
  host.current = currentHost
  const [stale, setStale] = useState(false)
  const query = useQuery({
    queryKey: ['settings-changes', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
  const bornLive = useRef(live)
  const seenStatus = useRef<string | null>(null)
  const status = query.data?.status ?? null
  const agentId = query.data?.agent_id ?? null
  useEffect(() => {
    if (!status || !agentId) return
    const before = seenStatus.current
    seenStatus.current = status
    if (status !== 'applied' || before === 'applied') return
    if (before === null && !bornLive.current) return
    if (refreshedApplied.has(id)) return
    refreshedApplied.add(id)
    refreshAgent(queryClient, agentId, host.current)
  }, [status, agentId, id, queryClient])
  const act = useMutation({
    mutationFn: (action: Action) => client[action](id),
    onSuccess: (row: SettingsChange, action) => {
      if (deletesAgent(row)) host.current?.onAgentDeleted(row.agent_id)
      if (action !== 'undo' && row.status !== 'pending')
        client.onDecided?.({
          id: row.id,
          action,
          agentId: row.agent_id,
          agentName: row.agent_name ?? 'the agent',
          summary: changeSummary(row.changes),
          deletesAgent: deletesAgent(row),
        })
      queryClient.setQueryData(['settings-changes', id], row)
      toast.success(DONE[action])
    },
    onError: (error: unknown, action) => {
      if (action !== 'undo' && isChangedSince(error)) setStale(true)
      toast.error(changeErrorText(error))
    },
    onSettled: (row) => {
      void queryClient.invalidateQueries({ queryKey: ['settings-changes', id] })
      if (row) refreshAgent(queryClient, row.agent_id, host.current)
    },
  })
  return { query, act, stale }
}
