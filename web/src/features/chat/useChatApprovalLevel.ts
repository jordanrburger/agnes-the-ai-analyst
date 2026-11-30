import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { guardOn } from '../../bootstrap'
import { profileKeys, type ApprovalLevel } from '../me-profile/api'
import {
  APPROVAL_LEVEL_NAMES,
  APPROVAL_LEVEL_QUERY_KEY,
  approvalLevelOptionsWithin,
} from '../me-profile/approvalLevelOptions'
import { toast } from '../../patterns/toast'
import {
  approvalHintFor,
  forgetApprovalHint,
  rememberApprovalHint,
} from '../agents-list/revealHints'

export interface ChatApprovalLevel {
  scope: 'default' | 'agent'
  effective: ApprovalLevel
  override: ApprovalLevel | null
  limit: ApprovalLevel
  options: { value: ApprovalLevel; label: string }[]
  saving: boolean
  pick: (level: ApprovalLevel | null) => void
  refresh: () => void
}

export interface StopAsking {
  offered: boolean
  request: (requestId: string) => void
  settle: (requestId: string, decision: string) => void
}

const NO_STOP: StopAsking = { offered: false, request: () => undefined, settle: () => undefined }

export const StopAskingContext = createContext<StopAsking>(NO_STOP)

export const useStopAsking = () => useContext(StopAskingContext)

interface LevelRead {
  effective: ApprovalLevel
  override: ApprovalLevel | null
  limit: ApprovalLevel
}

const isLevel = (value: string | null): value is ApprovalLevel =>
  value !== null && Object.prototype.hasOwnProperty.call(APPROVAL_LEVEL_NAMES, value)

const rememberedLevel = (key: string): LevelRead | undefined => {
  const hint = approvalHintFor(key)
  if (!hint || !isLevel(hint.effective) || !isLevel(hint.limit)) return undefined
  if (hint.override !== null && !isLevel(hint.override)) return undefined
  return { effective: hint.effective, override: hint.override, limit: hint.limit }
}

const remembered = (key: string, read: LevelRead): LevelRead => {
  rememberApprovalHint(key, read)
  return read
}

const switchedOff = (error: unknown) =>
  error instanceof ApiError && (error.status === 404 || error.status === 501)

export function useChatApprovalLevel({
  api,
  agentId,
  isDefault,
  known = true,
}: {
  api: ApiClient
  agentId: string | null
  isDefault: boolean
  known?: boolean
}): {
  level: ChatApprovalLevel | null
  failed: boolean
  pending: boolean
  stopAsking: StopAsking
} {
  const queryClient = useQueryClient()
  const agent = !isDefault && agentId ? agentId : null
  const hintKey = agent ?? 'default'
  const queryKey = [...APPROVAL_LEVEL_QUERY_KEY, hintKey]
  const [levelsOn] = useState(() => guardOn('approval_levels'))
  const hinted = known && levelsOn ? rememberedLevel(hintKey) : undefined
  const read = useQuery({
    queryKey,
    enabled: known && levelsOn,
    initialData: hinted,
    initialDataUpdatedAt: 0,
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
          return remembered(hintKey, {
            effective: row.effective,
            override: row.level ?? null,
            limit: row.limit,
          })
        }
        const row = await unwrap(api.GET('/api/me/preferences/approval-level'))
        return remembered(hintKey, { effective: row.effective, override: null, limit: row.limit })
      } catch (error) {
        if (switchedOff(error)) {
          forgetApprovalHint(hintKey)
          return null
        }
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
      await queryClient.invalidateQueries({ queryKey: APPROVAL_LEVEL_QUERY_KEY })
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
  const pending = useRef(new Set<string>())
  const mutate = useRef(save.mutate)
  mutate.current = save.mutate
  const request = useCallback((requestId: string) => {
    pending.current.add(requestId)
  }, [])
  const settle = useCallback((requestId: string, decision: string) => {
    if (!pending.current.delete(requestId)) return
    if (decision === 'allow' || decision === 'allow_session') mutate.current('except_critical')
  }, [])
  const data = levelsOn ? read.data : null
  if (!data)
    return {
      level: null,
      failed: levelsOn && read.isError,
      pending: levelsOn && read.isPending,
      stopAsking: { ...NO_STOP, settle },
    }
  const options = approvalLevelOptionsWithin(data.limit)
  const level: ChatApprovalLevel = {
    scope: agent ? 'agent' : 'default',
    effective: data.effective,
    override: data.override,
    limit: data.limit,
    options,
    saving: save.isPending,
    pick: (next) => save.mutate(next),
    refresh: () => void read.refetch(),
  }
  const stopAsking: StopAsking = {
    offered:
      data.effective === 'ask' &&
      options.some((option) => option.value === 'except_critical') &&
      !save.isPending,
    request,
    settle,
  }
  return { level, failed: false, pending: false, stopAsking }
}
