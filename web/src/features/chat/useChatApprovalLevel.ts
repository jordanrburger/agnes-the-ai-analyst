import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { profileKeys, type ApprovalLevel } from '../me-profile/api'
import {
  APPROVAL_LEVEL_NAMES,
  approvalLevelOptionsWithin,
} from '../me-profile/approvalLevelOptions'
import { toast } from '../../patterns/toast'

export interface ChatApprovalLevel {
  scope: 'default' | 'agent'
  effective: ApprovalLevel
  override: ApprovalLevel | null
  limit: ApprovalLevel
  options: { value: ApprovalLevel; label: string }[]
  saving: boolean
  pick: (level: ApprovalLevel | null) => void
}

export interface StopAsking {
  offered: boolean
  stop: () => void
}

const NO_STOP: StopAsking = { offered: false, stop: () => undefined }

export const StopAskingContext = createContext<StopAsking>(NO_STOP)

export const useStopAsking = () => useContext(StopAskingContext)

const switchedOff = (error: unknown) => error instanceof ApiError && error.status === 404

export function useChatApprovalLevel({
  api,
  agentId,
  isDefault,
}: {
  api: ApiClient
  agentId: string | null
  isDefault: boolean
}): { level: ChatApprovalLevel | null; failed: boolean; stopAsking: StopAsking } {
  const queryClient = useQueryClient()
  const agent = !isDefault && agentId ? agentId : null
  const queryKey = ['chat', 'approval-level', agent ?? 'default']
  const read = useQuery({
    queryKey,
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      try {
        if (agent) {
          const row = await unwrap(
            api.GET('/api/me/preferences/approval-level/agents/{agent_id}', {
              params: { path: { agent_id: agent } },
            }),
          )
          return { effective: row.effective, override: row.level ?? null, limit: row.limit }
        }
        const row = await unwrap(api.GET('/api/me/preferences/approval-level'))
        return { effective: row.effective, override: null, limit: row.limit }
      } catch (error) {
        if (switchedOff(error)) return null
        throw error
      }
    },
  })
  const save = useMutation({
    mutationFn: async (level: ApprovalLevel | null) => {
      if (agent) {
        await unwrap(
          api.PUT('/api/me/preferences/approval-level/agents/{agent_id}', {
            params: { path: { agent_id: agent } },
            body: { level },
          }),
        )
        return
      }
      if (level !== null)
        await unwrap(api.PUT('/api/me/preferences/approval-level', { body: { level } }))
    },
    onSuccess: async (_saved, level) => {
      await queryClient.invalidateQueries({ queryKey: ['chat', 'approval-level'] })
      void queryClient.invalidateQueries({ queryKey: profileKeys.profile })
      void queryClient.invalidateQueries({ queryKey: ['agent-panel-settings'] })
      void queryClient.invalidateQueries({ queryKey: ['my-approval-level'] })
      toast.success(
        level === null
          ? 'Agent approvals saved: this agent follows your default'
          : `Agent approvals saved: ${APPROVAL_LEVEL_NAMES[level]}`,
      )
    },
    onError: () =>
      toast.error('Changing when agents ask failed. Try again, or use Settings › Access.'),
  })
  const data = read.data
  if (!data) return { level: null, failed: read.isError, stopAsking: NO_STOP }
  const options = approvalLevelOptionsWithin(data.limit)
  const level: ChatApprovalLevel = {
    scope: agent ? 'agent' : 'default',
    effective: data.effective,
    override: data.override,
    limit: data.limit,
    options,
    saving: save.isPending,
    pick: (next) => save.mutate(next),
  }
  const stopAsking: StopAsking = {
    offered:
      data.effective === 'ask' &&
      options.some((option) => option.value === 'except_critical') &&
      !save.isPending,
    stop: () => save.mutate('except_critical'),
  }
  return { level, failed: false, stopAsking }
}
