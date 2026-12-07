import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, type ReactNode } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { IndexPage } from '../../patterns'
import { issuesApi } from '../../features/issues/api'
import {
  listStateOf,
  useIssuesList,
  validateIssuesSearch,
  type IssuesSearch,
} from '../../features/issues/useIssuesList'
import {
  keptFilters,
  STAFF_ISSUE_FILTERS,
  type IssueFilterKey,
} from '../../features/issues/issueFacets'
import type { IssueQueueRow } from '../../features/issues/types'
import { humanError } from '../../api/errorMessages'
import { stringifySearch } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'

declare global {
  interface Window {
    AgnesIssueReport?: { open: () => void }
  }
}

type Scope = 'mine' | 'assigned' | 'shared'

const SUBJECTS: Record<Scope, string> = {
  mine: 'Everything you’ve reported through “Report a problem”, and where each one stands.',
  assigned: 'Reports assigned to a team you are in. Reply, resolve, or pass one to another team.',
  shared: 'Reports someone else filed and added you to. Read them and reply as they can.',
}

const LABELS: Record<Scope, string> = {
  mine: 'My reports',
  assigned: 'Assigned to my teams',
  shared: 'Shared with me',
}

const EMPTY: Record<Scope, ReactNode> = {
  mine: (
    <>
      <p>You haven&rsquo;t reported anything yet.</p>
      <p>
        Click <strong>Report a problem</strong> on this page, or in the Help menu, to file one.
      </p>
    </>
  ),
  assigned: (
    <p>
      Nothing is assigned to your teams. A report shows up here when triage or a teammate assigns it
      to a team you are in, and you get an item in your Inbox when it does.
    </p>
  ),
  shared: (
    <p>
      Nobody has added you to a report yet. When someone does, it shows up here and you get its
      updates in your Inbox.
    </p>
  ),
}

const QUERY_BASE = ['my-issues'] as const

const FILTERS: Record<Scope, readonly IssueFilterKey[]> = {
  mine: ['category', 'created'],
  assigned: STAFF_ISSUE_FILTERS,
  shared: ['category', 'reporter', 'created'],
}

const ISSUE_REPORTED_EVENT = 'agnes:issue-reported'

type MyIssuesSearch = IssuesSearch & { scope?: 'assigned' | 'shared' }

function validateSearch(raw: Record<string, unknown>): MyIssuesSearch {
  return {
    ...validateIssuesSearch(raw),
    ...(raw.scope === 'assigned' || raw.scope === 'shared' ? { scope: raw.scope } : {}),
  }
}

function scopeHref(scope: Scope, search: MyIssuesSearch): string {
  return (
    '/me/issues' +
    stringifySearch({
      ...(scope === 'mine' ? {} : { scope }),
      ...listStateOf(search, FILTERS[scope]),
    })
  )
}

export const Route = createFileRoute('/me/issues')({
  validateSearch,
  component: MyIssuesRoute,
})

function MyIssuesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const queryClient = useQueryClient()
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const navigate = Route.useNavigate()
  const current: Scope = search.scope ?? 'mine'
  const onAssigned = current === 'assigned'

  const update = (patch: Partial<MyIssuesSearch>) =>
    void navigate({
      resetScroll: false,
      search: (prev: MyIssuesSearch) => ({ ...prev, ...patch }),
      replace: true,
    })

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: QUERY_BASE }),
    [queryClient],
  )

  useEffect(() => {
    window.addEventListener(ISSUE_REPORTED_EVENT, refresh)
    return () => window.removeEventListener(ISSUE_REPORTED_EVENT, refresh)
  }, [refresh])

  const escalate = useMutation({
    mutationFn: () => client.escalate(search.report!),
    onSuccess: (done: { report: IssueQueueRow }) => {
      toast('Sent #' + done.report.number + ' to the team.', 'success')
      return refresh()
    },
    onError: (e: Error) => {
      toast(humanError(e), 'error')
      return refresh()
    },
  })

  const list = useIssuesList({
    client,
    queryBase: QUERY_BASE,
    search,
    update,
    source: { key: current, load: client[current] },
    filters: FILTERS[current],
    header: { eyebrow: 'Account', title: LABELS[current], subtitle: SUBJECTS[current] },
    views: ({ responderQueue }) => ({
      items: (['mine', 'assigned', 'shared'] as const)
        .filter((id) => id !== 'assigned' || responderQueue || onAssigned)
        .map((id) => ({ id, label: LABELS[id], href: scopeHref(id, search) })),
      active: current,
      onSelect: (id) => {
        const scope: Scope = id === 'assigned' || id === 'shared' ? id : 'mine'
        update({
          scope: scope === 'mine' ? undefined : scope,
          report: undefined,
          f: keptFilters(search.f, FILTERS[scope]),
        })
      },
    }),
    primaryAction: { label: 'Report a problem', onClick: () => window.AgnesIssueReport?.open() },
    searchPlaceholder: 'Title, message or #number…',
    table: {
      basePath: scopeHref(current, search),
      viewer: onAssigned ? 'admin' : current === 'shared' ? 'participant' : 'reporter',
      showTeam: onAssigned,
    },
    messages: { loading: 'Loading…', empty: EMPTY[current] },
    panel: {
      viewer: (detail) =>
        detail?.triage ? 'admin' : current === 'shared' ? 'participant' : 'reporter',
      actions: (_detail, responderPanel) => responderPanel,
      responder: { onReassigned: () => update({ report: undefined }) },
      sheet: {
        onEscalate: () => escalate.mutate(),
        escalating: escalate.isPending,
        onReportNew: window.AgnesIssueReport
          ? () => {
              update({ report: undefined })
              window.AgnesIssueReport?.open()
            }
          : undefined,
      },
    },
  })

  return (
    <IndexPage<IssueQueueRow> {...list.props} search={list.search}>
      {list.body}
    </IndexPage>
  )
}
