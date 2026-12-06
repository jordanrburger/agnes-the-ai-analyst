import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { refreshInboxCount } from './inboxCount'
import { ALL_OF } from './keys'
import type { WorkflowTask } from './types'

export function useAnswerTask(api: ApiClient, refresh: readonly (readonly unknown[])[]) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [problems, setProblems] = useState<Record<string, string>>({})
  const mutation = useMutation({
    mutationFn: ({ task, body }: { task: WorkflowTask; body: Record<string, unknown> }) =>
      client.answerTask(task.id, body),
    onSuccess: async (_result, { task }) => {
      setProblems((current) => ({ ...current, [task.id]: '' }))
      toast.success('Answer sent')
      refreshInboxCount(api, queryClient)
      await Promise.all([
        ...(task.artifact_id
          ? [queryClient.invalidateQueries({ queryKey: ALL_OF(task.artifact_id) })]
          : []),
        ...refresh.map((key) => queryClient.invalidateQueries({ queryKey: key })),
      ])
    },
    onError: async (error: unknown, { task }) => {
      setProblems((current) => ({ ...current, [task.id]: workflowError(error) }))
      await Promise.all(refresh.map((key) => queryClient.invalidateQueries({ queryKey: key })))
    },
  })
  return {
    problems,
    busyTaskId: mutation.isPending ? mutation.variables?.task.id : undefined,
    answer: (task: WorkflowTask, body: Record<string, unknown>) => mutation.mutate({ task, body }),
  }
}
