import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import type { WorkflowApproval } from './types'

export type Choice = { approval: WorkflowApproval; decision: 'approve' | 'reject' }

export function useApprovalDecision(api: ApiClient, refresh: readonly (readonly unknown[])[]) {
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
  const refetch = () =>
    Promise.all(refresh.map((key) => queryClient.invalidateQueries({ queryKey: key })))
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
      toast.success(picked.decision === 'approve' ? 'Approved' : 'Rejected')
      await refetch()
    },
    onError: async (error: unknown) => {
      const message = workflowError(error)
      setProblem(message)
      toast.error(message)
      await refetch()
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
