import { useQuery } from '@tanstack/react-query'
import type { WorkflowsApi } from './api'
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
