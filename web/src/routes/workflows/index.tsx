import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { workflowsApi } from '../../features/workflows/api'
import { ORDERINGS, ownerOf, searchText, workflowColumns } from '../../features/workflows/columns'
import { LIST_KEY } from '../../features/workflows/keys'
import { InstanceWorkflowDialog } from '../../features/workflows/InstanceWorkflowDialog'
import { NewWorkflowDialog } from '../../features/workflows/NewWorkflowDialog'
import { WriteWorkflowDialog } from '../../features/workflows/WriteWorkflowDialog'
import { workflowState } from '../../features/workflows/present'
import type { WorkflowListItem } from '../../features/workflows/types'
import { IndexPage, Note, type FacetSelection } from '../../patterns'

interface WorkflowsSearch {
  q?: string
  state?: string
  owner?: string
  sort?: string
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): WorkflowsSearch {
  const sort = text(raw.sort)
  return {
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(text(raw.state) && { state: text(raw.state) }),
    ...(text(raw.owner) && { owner: text(raw.owner) }),
    ...(sort && ORDERINGS.some((o) => o.id === sort) && sort !== 'updated' && { sort }),
  }
}

function split(value: string | undefined): string[] {
  return value ? value.split(',').filter(Boolean) : []
}

export const Route = createFileRoute('/workflows/')({
  validateSearch,
  component: WorkflowsRoute,
})

function WorkflowsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const client = useMemo(() => workflowsApi(api), [api])
  const workflows = useQuery({ queryKey: LIST_KEY, queryFn: client.list })
  const viewer = useMemo(
    () => ({
      id: bootstrap.user.id,
      email: bootstrap.user.email,
      isAdmin: bootstrap.user.is_admin,
    }),
    [bootstrap.user],
  )
  const columns = useMemo(() => workflowColumns(viewer), [viewer])
  const update = (patch: Partial<WorkflowsSearch>) =>
    void navigate({
      resetScroll: false,
      replace: true,
      search: (prev: WorkflowsSearch) => ({ ...prev, ...patch }),
    })
  const selection: FacetSelection = { state: split(search.state), owner: split(search.owner) }
  const [creating, setCreating] = useState(false)
  const [writing, setWriting] = useState<{ goal: string } | null>(null)
  const [settingUp, setSettingUp] = useState<{ goal: string } | null>(null)
  const canAuthor = bootstrap.flags?.guards.agent_workflows_authoring === true
  const canInstance = bootstrap.flags?.guards.agent_workflows_instance_authoring === true

  return (
    <IndexPage<WorkflowListItem>
      header={{
        title: 'Workflows',
        count: 'auto',
        subtitle:
          'Processes written down as steps, checked before they can run and run with one person’s rights.',
      }}
      primaryAction={
        canAuthor
          ? { label: 'New workflow', onClick: () => setCreating(true) }
          : canInstance
            ? { label: 'New instance workflow', onClick: () => setSettingUp({ goal: '' }) }
            : undefined
      }
      search={{
        label: 'Search workflows',
        placeholder: 'Search by name or owner',
        value: search.q ?? '',
        onChange: (next) => update({ q: next.trim() === '' ? undefined : next }),
        searchText,
      }}
      facets={{
        label: 'Filter workflows',
        noun: 'workflow',
        list: [
          {
            key: 'state',
            label: 'State',
            values: (row: WorkflowListItem) => [workflowState(row).label],
            order: ['Active', 'Paused', 'Draft'],
          },
          {
            key: 'owner',
            label: 'Owner',
            values: (row: WorkflowListItem) => [ownerOf(row, viewer)],
          },
        ],
        selection,
        onChange: (next: FacetSelection) =>
          update({
            state: (next.state ?? []).join(',') || undefined,
            owner: (next.owner ?? []).join(',') || undefined,
          }),
      }}
      display={{
        ordering: {
          items: ORDERINGS,
          value: search.sort ?? 'updated',
          onChange: (next) => update({ sort: next === 'updated' ? undefined : next }),
        },
      }}
      notice={
        workflows.data?.truncated ? (
          <Note role="status" tone="warn">
            Showing the most recently changed workflows; the list may be incomplete. Narrow it with
            the search and filters.
          </Note>
        ) : undefined
      }
      query={{
        data: workflows.data?.rows,
        isPending: workflows.isPending,
        isError: workflows.isError,
        error: workflows.error,
      }}
      body={{
        columns,
        rowKey: (row) => row.artifact_id,
        messages: {
          loading: 'Loading workflows…',
          empty: (
            <>
              <p>There are no workflows you can open yet.</p>
              <p>
                Start one with New workflow, from a template or your own words, or ask your agent to
                turn a repeating process into a workflow.
              </p>
            </>
          ),
          failed: workflows.error ? 'Failed to load: ' + humanError(workflows.error) : undefined,
        },
      }}
    >
      {canAuthor ? (
        <>
          <NewWorkflowDialog
            open={creating}
            client={client}
            email={bootstrap.user.email ?? ''}
            canInstance={canInstance}
            onClose={() => setCreating(false)}
            onWrite={(goal) => {
              setCreating(false)
              setWriting({ goal })
            }}
            onInstance={(goal) => {
              setCreating(false)
              setSettingUp({ goal })
            }}
          />
          <WriteWorkflowDialog
            open={writing !== null}
            client={client}
            goal={writing?.goal ?? ''}
            onClose={() => setWriting(null)}
          />
        </>
      ) : null}
      {canInstance ? (
        <InstanceWorkflowDialog
          open={settingUp !== null}
          client={client}
          goal={settingUp?.goal ?? ''}
          onClose={() => setSettingUp(null)}
        />
      ) : null}
    </IndexPage>
  )
}
