import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useMemo, useState } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import {
  BuiltInJobsSection,
  validateBuiltInJobsSearch,
  type BuiltInJobsSearch,
} from '../../features/workflows/BuiltInJobsSection'
import { InstanceWorkflowDialog } from '../../features/workflows/InstanceWorkflowDialog'
import { validateWorkflowsSearch, type WorkflowsSearch } from '../../features/workflows/listState'
import { NewWorkflowDialog } from '../../features/workflows/NewWorkflowDialog'
import { serviceWorkflowsEmpty } from '../../features/workflows/ServiceWorkflows'
import { SERVICE_WORKFLOWS, WorkflowsList } from '../../features/workflows/WorkflowsList'
import { useValidatedSearch } from '../../useValidatedSearch'
import { useBrand } from '../../brand'

type ServiceWorkflowsSearch = WorkflowsSearch & BuiltInJobsSearch

function validateSearch(raw: Record<string, unknown>): ServiceWorkflowsSearch {
  return { ...validateWorkflowsSearch(raw), ...validateBuiltInJobsSearch(raw) }
}

export const Route = createFileRoute('/admin/service-workflows')({
  validateSearch,
  component: ServiceWorkflowsRoute,
})

const OFF = <p>Workflows are off on this server.</p>

function ServiceWorkflowsRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const client = useMemo(() => workflowsApi(api), [api])
  const viewer = useMemo(
    () => ({
      id: bootstrap.user.id,
      email: bootstrap.user.email,
      isAdmin: bootstrap.user.is_admin,
    }),
    [bootstrap.user],
  )
  const workflowsOn = bootstrap.flags?.guards.agent_workflows !== false
  const canInstance = bootstrap.flags?.guards.agent_workflows_instance_authoring === true
  const designable = bootstrap.flags?.guards.agent_workflows_authoring === true
  const [settingUp, setSettingUp] = useState<{ goal: string } | null>(null)
  const [creating, setCreating] = useState(false)
  const onSearchChange = useCallback(
    (patch: Partial<ServiceWorkflowsSearch>, options?: { replace?: boolean }) =>
      void navigate({
        resetScroll: false,
        replace: options?.replace,
        search: (prev: ServiceWorkflowsSearch) => ({ ...prev, ...patch }),
      }),
    [navigate],
  )

  return (
    <WorkflowsList
      api={api}
      viewer={viewer}
      search={search}
      onSearchChange={onSearchChange}
      onOpen={(href) => void navigate({ href })}
      include={SERVICE_WORKFLOWS}
      title="Service workflows"
      subtitle={
        workflowsOn
          ? `Automation that runs for the whole instance: service workflows admins operate, and the jobs ${brand.full} runs on its own.`
          : `The jobs ${brand.full} runs on its own schedule. Workflows are off on this server.`
      }
      primaryAction={
        canInstance && workflowsOn
          ? {
              label: 'New service workflow',
              onClick: () => (designable ? setCreating(true) : setSettingUp({ goal: '' })),
            }
          : undefined
      }
      messages={{
        empty: <p>{serviceWorkflowsEmpty(canInstance, 'New service workflow')}</p>,
        off: workflowsOn ? undefined : OFF,
      }}
      extraSections={
        <BuiltInJobsSection api={api} search={search} onSearchChange={onSearchChange} />
      }
      dialogs={
        <>
          {canInstance && designable ? (
            <NewWorkflowDialog
              instance
              open={creating}
              client={client}
              onClose={() => setCreating(false)}
            />
          ) : null}
          {canInstance && !designable ? (
            <InstanceWorkflowDialog
              open={settingUp !== null}
              client={client}
              goal={settingUp?.goal ?? ''}
              onClose={() => setSettingUp(null)}
            />
          ) : null}
        </>
      }
    />
  )
}
