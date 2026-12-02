import { createFileRoute } from '@tanstack/react-router'
import { listSearch, useUrlSearchTerm } from '../../patterns/listState'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import {
  ExclusiveFacetFilter,
  IndexPage,
  SidePanel,
  ViewTabs,
  type ExclusiveFacet,
} from '../../patterns'
import { useCommentComposer } from '../../features/issues/useCommentComposer'
import { DETAIL_REFRESH_MS, issuesApi, LIST_REFRESH_MS } from '../../features/issues/api'
import { issueColumns } from '../../features/issues/columns'
import {
  IssueDetailSheetBody,
  issueDetailSubtitle,
  issueDetailTitle,
} from '../../features/issues/IssueDetailSheet'
import { useIssueResponderPanel } from '../../features/issues/useIssueResponderPanel'
import { useIssueParticipantsPanel } from '../../features/issues/IssueParticipantsPanel'
import type { IssueQueueRow, IssueQueueStatus } from '../../features/issues/types'
import { humanError } from '../../api/errorMessages'
import { useValidatedSearch } from '../../useValidatedSearch'

declare global {
  interface Window {
    AgnesIssueReport?: { open: () => void }
  }
}

const SUBJECT = 'Everything you’ve reported through “Report a problem”, and where each one stands.'

const ASSIGNED_SUBJECT =
  'Reports assigned to a team you are in. Reply, resolve, or pass one to another team.'

const SHARED_SUBJECT =
  'Reports someone else filed and added you to. Read them and reply as they can.'

type Scope = 'mine' | 'assigned' | 'shared'

const SUBJECTS: Record<Scope, string> = {
  mine: SUBJECT,
  assigned: ASSIGNED_SUBJECT,
  shared: SHARED_SUBJECT,
}

const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Filter by status',
  options: [
    { value: 'active', label: 'Open' },
    { value: 'resolved', label: 'Resolved' },
    { value: 'all', label: 'All' },
  ],
  defaultValue: 'active',
}

const QUERY_BASE = ['my-issues'] as const

const ISSUE_REPORTED_EVENT = 'agnes:issue-reported'

type MyIssuesSearch = { report?: string; scope?: 'assigned' | 'shared'; q?: string }

function validateSearch(raw: Record<string, unknown>): MyIssuesSearch {
  const { q } = listSearch(raw)
  return {
    ...(typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}),
    ...(raw.scope === 'assigned' || raw.scope === 'shared' ? { scope: raw.scope } : {}),
    ...(q ? { q } : {}),
  }
}

function scopeHref(scope: Scope): string {
  return scope === 'mine' ? '/me/issues' : '/me/issues?scope=' + scope
}

export const Route = createFileRoute('/me/issues')({
  validateSearch,
  component: MyIssuesRoute,
})

function MyIssuesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<IssueQueueStatus>('active')
  const routed = useValidatedSearch(Route)
  const { report: openId, scope, q } = useMemo(() => validateSearch(routed), [routed])
  const navigate = Route.useNavigate()
  const { term, setTerm } = useUrlSearchTerm()

  const openReport = (id: string | null) => {
    void navigate({
      resetScroll: false,
      search: { ...(scope ? { scope } : {}), ...(q ? { q } : {}), ...(id ? { report: id } : {}) },
      replace: true,
    })
  }

  const mine = useQuery({
    queryKey: [...QUERY_BASE, status, q ?? ''],
    queryFn: () => client.mine(status, q),
    refetchInterval: LIST_REFRESH_MS,
  })
  const responderQueue = mine.data?.responderQueue === true
  const current: Scope = scope ?? 'mine'
  const onAssigned = current === 'assigned'
  const onShared = current === 'shared'
  const scoped = useQuery({
    queryKey: [...QUERY_BASE, current, status, q ?? ''],
    queryFn: () => (onAssigned ? client.assigned(status, q) : client.shared(status, q)),
    enabled: current !== 'mine',
    refetchInterval: LIST_REFRESH_MS,
  })
  const issues = current === 'mine' ? mine : scoped

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: QUERY_BASE }),
    [queryClient],
  )

  useEffect(() => {
    window.addEventListener(ISSUE_REPORTED_EVENT, refresh)
    return () => window.removeEventListener(ISSUE_REPORTED_EVENT, refresh)
  }, [refresh])

  const detail = useQuery({
    queryKey: [...QUERY_BASE, 'detail', openId],
    queryFn: () => client.detail(openId!),
    enabled: openId !== undefined,
    refetchInterval: DETAIL_REFRESH_MS,
  })

  const escalate = useMutation({
    mutationFn: () => client.escalate(openId!),
    onSuccess: (done) => {
      toast('Sent #' + done.report.number + ' to the team.', 'success')
      return refresh()
    },
    onError: (e: Error) => {
      toast(humanError(e), 'error')
      return refresh()
    },
  })

  const participantsPanel = useIssueParticipantsPanel(client, detail.data, refresh, () =>
    openReport(null),
  )
  const responderPanel = useIssueResponderPanel(client, detail.data, refresh, {
    onReassigned: () => openReport(null),
  })

  const composer = useCommentComposer({
    issueId: openId,
    postComment: client.comment,
    onChanged: refresh,
    toast,
    repliesClosed: detail.data?.replies_open === false,
    maxUploadBytes: detail.data?.max_upload_bytes,
  })

  useEffect(() => {
    if (issues.error) toast('Failed to load: ' + humanError(issues.error), 'error')
  }, [issues.error])

  const rows = issues.data?.rows
  const showCategory =
    issues.data?.categorizes ?? (rows ?? []).some((r) => Boolean(r.external_category))

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'My reports',
        subtitle: SUBJECTS[current],
      }}
      views={
        <ViewTabs
          views={[
            { id: 'mine', label: 'My reports', href: scopeHref('mine') },
            ...(responderQueue || onAssigned
              ? [{ id: 'assigned', label: 'Assigned to my teams', href: scopeHref('assigned') }]
              : []),
            { id: 'shared', label: 'Shared with me', href: scopeHref('shared') },
          ]}
          activeId={current}
          onSelect={(id) =>
            void navigate({
              search: {
                ...(id === 'assigned' || id === 'shared' ? { scope: id } : {}),
                ...(q ? { q } : {}),
              },
              replace: true,
              resetScroll: false,
            })
          }
        />
      }
      search={{
        label: 'Search reports',
        placeholder: 'Title, message or #number…',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      filter={
        <ExclusiveFacetFilter
          facet={STATUS_FACET}
          value={status}
          onChange={(next) => setStatus(next as IssueQueueStatus)}
        />
      }
      primaryAction={{ label: 'Report a problem', onClick: () => window.AgnesIssueReport?.open() }}
      query={{
        data: rows,
        isPending: issues.isPending,
        isError: issues.isError,
        error: issues.error,
      }}
      body={{
        columns: issueColumns(showCategory, {
          basePath: scopeHref(current),
          viewer: onAssigned ? 'admin' : 'reporter',
          showTeam: onAssigned,
          showTicket:
            issues.data?.categorizes === true || (rows ?? []).some((r) => Boolean(r.external_key)),
          onOpen: (r) => openReport(r.id),
        }),
        rowKey: (r: IssueQueueRow) => r.id,
        onRowActivate: (r: IssueQueueRow) => openReport(r.id),
        tableExtraClassName: 'iss-table',
        messages: {
          loading: 'Loading…',
          empty: onAssigned ? (
            <p>
              Nothing is assigned to your teams. A report shows up here when triage or a teammate
              assigns it to a team you are in, and you get an item in your Inbox when it does.
            </p>
          ) : onShared ? (
            <p>
              Nobody has added you to a report yet. When someone does, it shows up here and you get
              its updates in your Inbox.
            </p>
          ) : (
            <>
              <p>You haven&rsquo;t reported anything yet.</p>
              <p>
                Click <strong>Report a problem</strong> on this page, or in the Help menu, to file
                one.
              </p>
            </>
          ),
          failed: issues.error ? 'Failed to load: ' + issues.error.message : undefined,
        },
      }}
    >
      <SidePanel
        open={openId !== undefined}
        onOpenChange={(open) => !open && openReport(null)}
        title={issueDetailTitle(detail.data)}
        subtitle={issueDetailSubtitle(detail.data)}
      >
        <IssueDetailSheetBody
          detail={detail.data}
          loading={detail.isPending}
          failed={detail.isError ? detail : null}
          composer={composer}
          viewer={detail.data?.triage ? 'admin' : 'reporter'}
          participantsPanel={participantsPanel}
          onOpenReport={openReport}
          onEscalate={() => escalate.mutate()}
          escalating={escalate.isPending}
          adminPanel={responderPanel}
          onReportNew={
            window.AgnesIssueReport
              ? () => {
                  openReport(null)
                  window.AgnesIssueReport?.open()
                }
              : undefined
          }
        />
      </SidePanel>
    </IndexPage>
  )
}
