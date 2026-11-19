import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { toast } from '../../patterns/toast'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import { RUNS_KEY } from './keys'
import type { WorkflowShow } from './types'

export function versionFormHref(id: string, version: number): string {
  return `/workflows/${encodeURIComponent(id)}/form?test=1&version=${version}`
}

export function testRunHref(id: string, runId: string): string {
  return `/workflows/${encodeURIComponent(id)}?tab=runs&run=${encodeURIComponent(runId)}`
}

export function useVersionTest(client: WorkflowsApi, show: WorkflowShow) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const id = show.artifact_id
  return useMutation({
    mutationFn: async (version: number) => {
      const shown =
        show.version?.version_number === version && show.version.definition
          ? show
          : await client.show(id, version)
      if (shown.version?.form_fields) return { version, form: true as const }
      return { version, run: await client.startVersionTest(id, version) }
    },
    onSuccess: async (result) => {
      if ('form' in result) {
        void router.navigate({ href: versionFormHref(id, result.version) })
        return
      }
      toast.success(`Test run of version ${result.version} started`)
      await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
      void router.navigate({ href: testRunHref(id, result.run.id) })
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
}
