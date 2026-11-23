import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { workflowsApi } from '../../features/workflows/api'
import { ORDERINGS, ownerOf, searchText, workflowColumns } from '../../features/workflows/columns'
import { BUILT_IN_JOBS_KEY, LIST_KEY } from '../../features/workflows/keys'
import { InstanceWorkflowDialog } from '../../features/workflows/InstanceWorkflowDialog'
import { NewWorkflowDialog } from '../../features/workflows/NewWorkflowDialog'
import { WriteWorkflowDialog } from '../../features/workflows/WriteWorkflowDialog'
import {
  MAINTENANCE,
  SERVICE_ORDERS,
  jobFailed,
  jobGroups,
  jobSearchText,
  type ServiceOrder,
} from '../../features/workflows/builtInJobs'
import { workflowState } from '../../features/workflows/present'
import {
  BUILT_IN_JOBS_DOC,
  BuiltInJobsEmpty,
  JOB_FACETS,
  builtInJobColumns,
  serviceWorkflowsEmpty,
} from '../../features/workflows/ServiceWorkflows'
import type { BuiltInJob, WorkflowListItem } from '../../features/workflows/types'
import {
  DisplayMenu,
  IndexPage,
  IndexSection,
  Note,
  StateView,
  StatusMark,
  ViewTabs,
  relativeAgo,
  sharedSection,
  type Facet,
  type FacetSelection,
} from '../../patterns'

type View = 'service'

interface WorkflowsSearch {
  view?: View
  q?: string
  state?: string
  owner?: string
  area?: string
  result?: string
  sort?: string
  order?: 'recent'
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value !== '' ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): WorkflowsSearch {
  const sort = text(raw.sort)
  return {
    ...(raw.view === 'service' && { view: 'service' as const }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(text(raw.state) && { state: text(raw.state) }),
    ...(text(raw.owner) && { owner: text(raw.owner) }),
    ...(text(raw.area) && { area: text(raw.area) }),
    ...(text(raw.result) && { result: text(raw.result) }),
    ...(sort && ORDERINGS.some((o) => o.id === sort) && sort !== 'updated' && { sort }),
    ...(raw.order === 'recent' && { order: 'recent' as const }),
  }
}

const NONE_COLLAPSED: ReadonlySet<string> = new Set()
const MAINTENANCE_COLLAPSED: ReadonlySet<string> = new Set([MAINTENANCE])

function split(value: string | undefined): string[] {
  return value ? value.split(',').filter(Boolean) : []
}

const STATE_FACET: Facet<WorkflowListItem> = {
  key: 'state',
  label: 'State',
  values: (row) => [workflowState(row).label],
  order: ['Active', 'Paused', 'Draft'],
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
  const viewer = useMemo(
    () => ({
      id: bootstrap.user.id,
      email: bootstrap.user.email,
      isAdmin: bootstrap.user.is_admin,
    }),
    [bootstrap.user],
  )
  const canAuthor = bootstrap.flags?.guards.agent_workflows_authoring === true
  const workflowsOn = bootstrap.flags?.guards.agent_workflows !== false
  const service = viewer.isAdmin && (search.view === 'service' || !canAuthor || !workflowsOn)
  const workflows = useQuery({ queryKey: LIST_KEY, queryFn: client.list, enabled: workflowsOn })
  const jobs = useQuery({
    queryKey: BUILT_IN_JOBS_KEY,
    queryFn: client.builtInJobs,
    enabled: service,
  })
  const columns = useMemo(() => workflowColumns(viewer), [viewer])
  const serviceColumns = useMemo(() => workflowColumns(viewer, true), [viewer])
  const jobColumns = useMemo(() => builtInJobColumns(), [])
  const update = (patch: Partial<WorkflowsSearch>) =>
    void navigate({
      resetScroll: false,
      replace: true,
      search: (prev: WorkflowsSearch) => ({ ...prev, ...patch }),
    })
  const [creating, setCreating] = useState(false)
  const [writing, setWriting] = useState<{ goal: string } | null>(null)
  const [settingUp, setSettingUp] = useState<{ goal: string } | null>(null)
  const canInstance = bootstrap.flags?.guards.agent_workflows_instance_authoring === true

  const peopleRows = useMemo(
    () => workflows.data?.rows.filter((row) => !row.instance),
    [workflows.data],
  )
  const serviceOrder: ServiceOrder = search.order === 'recent' ? 'recent' : 'name'
  const ordering = ORDERINGS.find((o) => o.id === (serviceOrder === 'recent' ? 'updated' : 'name'))!
  const serviceRows = useMemo(
    () =>
      workflows.data?.rows
        .filter((row) => row.instance)
        .sort((a, b) => ordering.compare?.(a, b) ?? 0),
    [workflows.data, ordering],
  )
  const jobRows = jobs.data?.rows
  const [collapsed, setCollapsed] = useState<ReadonlySet<string> | null>(null)
  const [jobsFolded, setJobsFolded] = useState(true)
  const [foldedWhileNarrowed, setFoldedWhileNarrowed] = useState<string | null>(null)
  const failedJobs = jobRows?.filter(jobFailed).length ?? 0
  const narrowed = Boolean(search.q || search.area || search.result || search.state)
  const narrowing = JSON.stringify([search.q, search.area, search.result, search.state])
  const jobsListed = jobs.data?.reported === true && (jobRows?.length ?? 0) > 0
  const jobsSectionFolded = !jobsListed
    ? false
    : narrowed
      ? foldedWhileNarrowed === narrowing
      : jobsFolded
  const foldJobs = (next: boolean) =>
    narrowed ? setFoldedWhileNarrowed(next ? narrowing : null) : setJobsFolded(next)
  const maintenanceFailed = jobRows?.some((row) => row.area === MAINTENANCE && jobFailed(row))
  const shownCollapsed: ReadonlySet<string> = narrowed
    ? NONE_COLLAPSED
    : (collapsed ?? (maintenanceFailed ? NONE_COLLAPSED : MAINTENANCE_COLLAPSED))

  const tabbed = viewer.isAdmin && canAuthor && workflowsOn
  const header = {
    title: workflowsOn ? 'Workflows' : 'Built-in jobs',
    count: service ? (serviceRows ? String(serviceRows.length) : undefined) : ('auto' as const),
    subtitle: !workflowsOn
      ? 'The jobs Agnes runs on its own schedule. Workflows are off on this server.'
      : tabbed || !service
        ? 'Processes written down as steps, checked before they can run and run with one person’s rights.'
        : 'Automation that runs for the whole instance: service workflows admins operate, and the jobs Agnes runs on its own.',
  }
  const views = tabbed ? (
    <ViewTabs
      views={[
        { id: 'people', label: 'Workflows', href: '/workflows' },
        { id: 'service', label: 'Service workflows', href: '/workflows?view=service' },
      ]}
      activeId={service ? 'service' : 'people'}
      onSelect={(id) =>
        void navigate({
          resetScroll: false,
          search: id === 'service' ? { view: 'service' } : {},
        })
      }
    />
  ) : undefined
  const dialogs = (
    <>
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
    </>
  )

  if (service) {
    const selection: FacetSelection = {
      state: split(search.state),
      area: split(search.area),
      result: split(search.result),
    }
    const stale = jobs.data?.reported && jobs.data.stale && jobs.data.seen_at
    return (
      <IndexPage
        header={header}
        views={views}
        primaryAction={
          canInstance && workflowsOn
            ? {
                label: tabbed ? 'New workflow' : 'New service workflow',
                onClick: () => setSettingUp({ goal: '' }),
              }
            : undefined
        }
        notice={
          stale ? (
            <Note
              role="status"
              tone="warn"
              action={{ label: 'How the list is filled', href: BUILT_IN_JOBS_DOC }}
            >
              The scheduler last reported {relativeAgo(jobs.data!.seen_at!)}. Its jobs may not be
              running.
            </Note>
          ) : undefined
        }
        sharedToolbar={{
          display: workflowsOn ? (
            <DisplayMenu
              ordering={{
                items: SERVICE_ORDERS,
                value: serviceOrder,
                onChange: (next) => update({ order: next === 'recent' ? 'recent' : undefined }),
              }}
            />
          ) : undefined,
          search: {
            label: workflowsOn
              ? 'Search service workflows and built-in jobs'
              : 'Search built-in jobs',
            placeholder: 'Search by name or area',
            value: search.q ?? '',
            onChange: (next) => update({ q: next.trim() === '' ? undefined : next }),
          },
          facets: {
            label: workflowsOn
              ? 'Filter service workflows and built-in jobs'
              : 'Filter built-in jobs',
            selection,
            onChange: (next: FacetSelection) =>
              update({
                state: (next.state ?? []).join(',') || undefined,
                area: (next.area ?? []).join(',') || undefined,
                result: (next.result ?? []).join(',') || undefined,
              }),
          },
          sections: [
            ...(workflowsOn
              ? [
                  sharedSection<WorkflowListItem>({
                    id: 'workflows',
                    name: 'Service workflows',
                    noun: 'service workflow',
                    rows: serviceRows,
                    isPending: workflows.isPending,
                    isError: workflows.isError,
                    refetch: workflows.refetch,
                    facets: [STATE_FACET],
                    searchText,
                  }),
                ]
              : []),
            sharedSection<BuiltInJob>({
              id: 'built-in-jobs',
              name: 'Built-in jobs',
              noun: 'built-in job',
              rows: jobRows,
              isPending: jobs.isPending,
              isError: jobs.isError,
              refetch: jobs.refetch,
              facets: JOB_FACETS,
              searchText: jobSearchText,
            }),
          ],
        }}
        sections={
          <>
            {workflowsOn ? (
              <IndexSection
                title="Service workflows"
                sectionId="workflows"
                query={{
                  data: serviceRows,
                  isPending: workflows.isPending,
                  isError: workflows.isError,
                  error: workflows.error,
                }}
                empty={
                  <StateView
                    state="empty"
                    message={serviceWorkflowsEmpty(
                      canInstance,
                      tabbed ? 'New workflow' : 'New service workflow',
                    )}
                  />
                }
                nothingFound="No service workflows match your search or filters."
                body={{
                  columns: serviceColumns,
                  rowKey: (row) => row.artifact_id,
                  messages: {
                    loading: 'Loading service workflows…',
                    empty: '',
                    failed: workflows.error
                      ? 'Failed to load: ' + humanError(workflows.error)
                      : undefined,
                  },
                }}
              />
            ) : null}
            <IndexSection
              title="Built-in jobs"
              sectionId="built-in-jobs"
              folded={jobsSectionFolded}
              onFoldedChange={foldJobs}
              actions={
                failedJobs > 0 ? (
                  <StatusMark tone="failed" label={`${failedJobs} failed`} />
                ) : undefined
              }
              query={{
                data: jobRows,
                isPending: jobs.isPending,
                isError: jobs.isError,
                error: jobs.error,
              }}
              empty={<BuiltInJobsEmpty reported={jobs.data?.reported === true} />}
              nothingFound="No built-in jobs match your search or filters."
              body={{
                columns: jobColumns,
                rowKey: (row) => row.name,
                groups: (rows) => jobGroups(rows, serviceOrder),
                collapsed: shownCollapsed,
                onCollapsedChange: setCollapsed,
                messages: {
                  loading: 'Loading built-in jobs…',
                  empty: '',
                  failed: jobs.error ? 'Failed to load: ' + humanError(jobs.error) : undefined,
                },
              }}
            />
          </>
        }
      >
        {dialogs}
      </IndexPage>
    )
  }

  const selection: FacetSelection = { state: split(search.state), owner: split(search.owner) }
  return (
    <IndexPage<WorkflowListItem>
      header={header}
      views={views}
      primaryAction={
        canAuthor
          ? { label: 'New workflow', onClick: () => setCreating(true) }
          : canInstance
            ? { label: 'New service workflow', onClick: () => setSettingUp({ goal: '' }) }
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
          STATE_FACET,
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
        data: peopleRows,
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
      {dialogs}
    </IndexPage>
  )
}
