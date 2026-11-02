import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { ALL_OF, RUNS_KEY } from './keys'
import { randomUuid } from '../../uuid'

export function useRunNow(api: ApiClient, artifactId: string) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const router = useRouter()
  const mutation = useMutation({
    mutationFn: (key: string) => client.startRun(artifactId, key),
    retry: (count, error) => count < 2 && error instanceof TypeError,
    onSuccess: async (run) => {
      toast.success(run.created === false ? 'That run was already started' : 'Run started')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: RUNS_KEY(artifactId) }),
        queryClient.invalidateQueries({ queryKey: ALL_OF(artifactId) }),
      ])
      void router.navigate({
        href: `/workflows/${encodeURIComponent(artifactId)}?tab=runs&run=${encodeURIComponent(run.id)}`,
      })
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  return {
    busy: mutation.isPending,
    start: () => {
      if (!mutation.isPending) mutation.mutate(randomUuid())
    },
  }
}
