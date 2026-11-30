import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { ALL_OF, LIST_KEY } from './keys'

export function usePauseResume(api: ApiClient) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const refresh = (id: string) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
      queryClient.invalidateQueries({ queryKey: LIST_KEY }),
    ])
  const pause = useMutation({
    mutationFn: (id: string) => client.pause(id),
    onSuccess: (_, id) => {
      toast.success('Paused. Nothing is dispatched while it is paused.')
      return refresh(id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  const resume = useMutation({
    mutationFn: (id: string) => client.resume(id),
    onSuccess: (_, id) => {
      toast.success('Resumed')
      return refresh(id)
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  return {
    busy: pause.isPending || resume.isPending,
    pause: (id: string) => pause.mutate(id),
    resume: (id: string) => resume.mutate(id),
  }
}
