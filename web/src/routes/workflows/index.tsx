import { createFileRoute, redirect } from '@tanstack/react-router'
import { useCallback, useMemo, useState } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import { ownerColumns, ownerFacet } from '../../features/workflows/columns'
import { PERSONAL_WORKFLOWS, WorkflowsList } from '../../features/workflows/WorkflowsList'
import {
  activeView,
  inView,
  VIEW_DESCRIPTIONS,
  VIEW_IDS,
  VIEW_LABELS,
  validateWorkflowsSearch,
  type ViewId,
  type WorkflowsSearch,
} from '../../features/workflows/listState'
import { NewWorkflowDialog } from '../../features/workflows/NewWorkflowDialog'
import type { WorkflowListItem } from '../../features/workflows/types'
import { SERVICE_WORKFLOWS_PAGE } from '../../features/workflows/paths'
import { useLookNext } from '../../patterns/look'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/workflows/')({
  validateSearch: validateWorkflowsSearch,
  beforeLoad: ({ context, search }) => {
    if (search.view === 'service' && context.bootstrap.user.is_admin)
      throw redirect({ href: SERVICE_WORKFLOWS_PAGE, replace: true })
  },
  component: WorkflowsRoute,
})

const EMPTY = (
  <>
    <p>There are no workflows you can open yet.</p>
    <p>
      Start one with New workflow, from a template or your own words, or ask your agent to turn a
      repeating process into a workflow.
    </p>
  </>
)

const VIEW_EMPTY: Partial<Record<ViewId, { title: string; message: string }>> = {
  mine: {
    title: 'No workflows of yours yet',
    message:
      'Start one with New workflow, from a template or your own words. The ones others shared with you are under All and Shared with me.',
  },
  shared: {
    title: 'Nothing shared with you yet',
    message: 'When someone shares a workflow with you or one of your groups, it shows here.',
  },
}

function WorkflowsRoute() {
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
  const canAuthor = bootstrap.flags?.guards.agent_workflows_authoring === true
  const [creating, setCreating] = useState(false)
  const onSearchChange = useCallback(
    (patch: Partial<WorkflowsSearch>, options?: { replace?: boolean }) =>
      void navigate({
        resetScroll: false,
        replace: options?.replace,
        search: (prev: WorkflowsSearch) => ({ ...prev, ...patch }),
      }),
    [navigate],
  )

  const lookNext = useLookNext()
  const view = activeView(search)
  const views = useMemo(
    () => ({
      items: VIEW_IDS.map((id) => ({
        id,
        label: VIEW_LABELS[id],
        href: id === 'all' ? '/workflows' : `/workflows?view=${id}`,
        hint: VIEW_DESCRIPTIONS[id],
        keep: (row: WorkflowListItem) => inView(id, row, viewer),
        empty: VIEW_EMPTY[id],
      })),
      active: view,
      onSelect: (id: string) =>
        onSearchChange(
          { view: id === 'all' ? undefined : (id as WorkflowsSearch['view']) },
          { replace: true },
        ),
    }),
    [viewer, view, onSearchChange],
  )
  const extraFacets = useMemo(() => [ownerFacet(viewer)], [viewer])
  const extraColumns = useMemo(() => ownerColumns(viewer), [viewer])

  return (
    <WorkflowsList
      api={api}
      viewer={viewer}
      search={search}
      onSearchChange={onSearchChange}
      onOpen={(href) => void navigate({ href })}
      include={PERSONAL_WORKFLOWS}
      title="Workflows"
      subtitle={lookNext ? undefined : VIEW_DESCRIPTIONS[view]}
      primaryAction={
        canAuthor ? { label: 'New workflow', onClick: () => setCreating(true) } : undefined
      }
      views={views}
      extraFacets={extraFacets}
      extraColumns={extraColumns}
      messages={{ empty: EMPTY }}
      dialogs={
        canAuthor ? (
          <NewWorkflowDialog open={creating} client={client} onClose={() => setCreating(false)} />
        ) : null
      }
    />
  )
}
