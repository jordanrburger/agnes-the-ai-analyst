import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { refreshInboxCount } from './inboxCount'
import { ALL_OF } from './keys'
import type { ApprovalAnswer, WorkflowApproval } from './types'

export type ApprovalRef = Pick<WorkflowApproval, 'id' | 'payload_hash' | 'reason_required'> &
  Partial<Pick<WorkflowApproval, 'artifact_id'>>

export type Choice = { approval: ApprovalRef; decision: ApprovalAnswer }

const DONE: Record<ApprovalAnswer, string> = {
  approve: 'Approved',
  reject: 'Rejected',
  retry: 'Asking the approving agent again',
  hand_to_person: 'Handed to a person',
}

export function useApprovalDecision(
  api: ApiClient,
  refresh: readonly (readonly unknown[])[],
  onDone?: (choice: Choice) => void,
) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [choice, setChoice] = useState<Choice | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const [reason, setReason] = useState('')
  const cancel = useCallback(() => {
    setChoice(null)
    setProblem(undefined)
    setReason('')
  }, [])
  const refetch = (artifactId?: string | null) => {
    refreshInboxCount(api, queryClient)
    return Promise.all([
      ...(artifactId ? [queryClient.invalidateQueries({ queryKey: ALL_OF(artifactId) })] : []),
      ...refresh.map((key) => queryClient.invalidateQueries({ queryKey: key })),
    ])
  }
  const mutation = useMutation({
    mutationFn: (picked: Choice) =>
      client.decideApproval(
        picked.approval.id,
        picked.decision,
        picked.approval.payload_hash,
        picked.decision === 'reject' ? reason.trim() : undefined,
      ),
    onSuccess: async (_result, picked) => {
      setChoice(null)
      setProblem(undefined)
      setReason('')
      toast.success(DONE[picked.decision])
      onDone?.(picked)
      await refetch(picked.approval.artifact_id)
    },
    onError: async (error: unknown, picked) => {
      const message = workflowError(error)
      setProblem(message)
      toast.error(message)
      await refetch(picked.approval.artifact_id)
    },
  })
  return {
    choice,
    problem,
    reason,
    busy: mutation.isPending,
    choose: setChoice,
    setReason,
    confirm: () => choice && mutation.mutate(choice),
    cancel,
  }
}
