import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { toast } from '../../patterns/toast'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import { isBlocking, readinessHref } from './readiness'
import { RUNS_KEY } from './keys'
import { workflowRunHref } from './paths'
import type { WorkflowShow } from './types'

export function versionFormHref(id: string, version: number): string {
  return `/workflows/${encodeURIComponent(id)}/form?test=1&version=${version}`
}

export function useVersionTest(client: WorkflowsApi, show: WorkflowShow | undefined) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const id = show?.artifact_id ?? ''
  return useMutation({
    mutationFn: async (version: number) => {
      const shown =
        show?.version?.version_number === version && show.version.definition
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
      void router.navigate({ href: workflowRunHref(id, result.run.id, show?.instance) })
    },
    onError: async (error: unknown, version: number) => {
      const message = workflowError(error)
      if (!/not ready to test/i.test(message)) {
        toast.error(message)
        return
      }
      const href = readinessHref(id, version, show?.instance)
      const action = {
        label: 'See the problem',
        onClick: () => void router.navigate({ href }),
      }
      try {
        const report = await client.readiness(id, false, version)
        const first = report.checks.find(isBlocking)?.message
        toast.error(first ? `Version ${version} is not ready to test: ${first}` : message, {
          action,
        })
      } catch {
        toast.error(message, { action })
      }
    },
  })
}
