import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { ALL_OF, LIST_KEY, RUNS_KEY } from './keys'
import { workflowRunHref } from './paths'

interface StartTarget {
  id: string
  instance?: boolean | null
}

interface StartVariables extends StartTarget {
  key: string
}

export function useStartRun(api: ApiClient) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const router = useRouter()
  const mutation = useMutation({
    mutationFn: (target: StartVariables) => client.startRun(target.id, target.key),
    retry: (count, error) => count < 2 && error instanceof TypeError,
    onSuccess: async (run, target) => {
      toast.success(run.created === false ? 'That run was already started' : 'Run started')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: RUNS_KEY(target.id) }),
        queryClient.invalidateQueries({ queryKey: ALL_OF(target.id) }),
        queryClient.invalidateQueries({ queryKey: LIST_KEY }),
      ])
      void router.navigate({ href: workflowRunHref(target.id, run.id, target.instance) })
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  return {
    busy: mutation.isPending,
    busyId: mutation.isPending ? mutation.variables?.id : undefined,
    start: (target: StartTarget) => {
      if (!mutation.isPending) mutation.mutate({ ...target, key: crypto.randomUUID() })
    },
  }
}

export function useRunNow(api: ApiClient, artifactId: string, instance?: boolean | null) {
  const run = useStartRun(api)
  return { busy: run.busy, start: () => run.start({ id: artifactId, instance }) }
}
