import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import { ACTIVATION_VERSION_KEY, FORM_KEY } from './keys'
import { isObj } from './present'
import type { WorkflowShow } from './types'

function declaresForm(definition: unknown): boolean {
  return isObj(definition) && isObj(definition.trigger) && isObj(definition.trigger.form)
}

export function useStartForm(
  client: WorkflowsApi,
  show: WorkflowShow | undefined,
  enabled: boolean,
) {
  const id = show?.artifact_id ?? ''
  const active = show?.active_version ?? null
  const activeShown = active !== null && show?.version?.version_number === active
  const activeFetched = useQuery({
    queryKey: ACTIVATION_VERSION_KEY(id, active),
    queryFn: () => client.show(id, active),
    enabled: enabled && id !== '' && active !== null && !activeShown,
  })
  const definition = activeShown
    ? show?.version?.definition
    : activeFetched.data?.version?.definition
  const declares = declaresForm(definition)
  const form = useQuery({
    queryKey: FORM_KEY(id),
    queryFn: () => client.form(id),
    enabled: enabled && id !== '' && declares,
    retry: false,
  })
  return {
    form: declares ? form.data : undefined,
    formError: declares ? form.error : null,
    checking: activeFetched.isLoading || form.isLoading,
    unknown: activeFetched.error,
  }
}

export function startCheckProblem(start: { formError: unknown; unknown: unknown }): string | null {
  if (start.unknown)
    return `Could not check how this workflow starts: ${workflowError(start.unknown)}`
  if (start.formError && !(start.formError instanceof ApiError && start.formError.status === 404))
    return `This workflow starts from its form, which cannot be opened now: ${workflowError(start.formError)}`
  return null
}
