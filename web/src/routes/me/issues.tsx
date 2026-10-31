import { createFileRoute } from '@tanstack/react-router'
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
import { IssueResponderPanel } from '../../features/issues/IssueResponderPanel'
import type { IssueQueueRow, IssueQueueStatus } from '../../features/issues/types'

declare global {
  interface Window {
    AgnesIssueReport?: { open: () => void }
  }
}

const SUBJECT = 'Everything you’ve reported through “Report a problem”, and where each one stands.'

const ASSIGNED_SUBJECT =
  'Reports assigned to a team you are in. Reply, resolve, or pass one to another team.'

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

type MyIssuesSearch = { report?: string; scope?: 'assigned' }

function validateSearch(raw: Record<string, unknown>): MyIssuesSearch {
  return {
    ...(typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}),
    ...(raw.scope === 'assigned' ? { scope: 'assigned' as const } : {}),
  }
}

function scopeHref(scope: 'mine' | 'assigned'): string {
  return scope === 'assigned' ? '/me/issues?scope=assigned' : '/me/issues'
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
  const { report: openId, scope } = Route.useSearch()
  const navigate = Route.useNavigate()

  const openReport = (id: string | null) => {
    void navigate({
      resetScroll: false,
      search: { ...(scope ? { scope } : {}), ...(id ? { report: id } : {}) },
      replace: true,
    })
  }

  const mine = useQuery({
    queryKey: [...QUERY_BASE, status],
    queryFn: () => client.mine(status),
    refetchInterval: LIST_REFRESH_MS,
  })
  const responderQueue = mine.data?.responderQueue === true
  const onAssigned = scope === 'assigned'
  const assigned = useQuery({
    queryKey: [...QUERY_BASE, 'assigned', status],
    queryFn: () => client.assigned(status),
    enabled: onAssigned,
    refetchInterval: LIST_REFRESH_MS,
  })
  const issues = onAssigned ? assigned : mine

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

  const resolve = useMutation({
    mutationFn: ({ note, version }: { note: string; version: number }) =>
      client.resolveAssigned(openId!, note, version),
    onSuccess: (done) => {
      toast('Resolved #' + (done.number ?? '') + '.', 'success')
      return refresh()
    },
    onError: (e: Error) => {
      toast(e.message, 'error')
      return refresh()
    },
  })

  const reassign = useMutation({
    mutationFn: ({ to, reason, version }: { to: string; reason: string; version: number }) =>
      client.reassign(openId!, to, reason, version),
    onSuccess: (done) => {
      toast(
        done.relinked_key
          ? 'Sent #' + done.number + ' to support again.'
          : 'Moved #' + done.number + ' to ' + done.responder.name + '.',
        'success',
      )
      openReport(null)
      return refresh()
    },
    onError: (e: Error) => {
      toast(e.message, 'error')
      return refresh()
    },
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
    if (issues.error) toast('Failed to load: ' + issues.error.message, 'error')
  }, [issues.error])

  const rows = issues.data?.rows
  const showCategory =
    issues.data?.categorizes ?? (rows ?? []).some((r) => Boolean(r.external_category))

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'My reports',
        subtitle: onAssigned ? ASSIGNED_SUBJECT : SUBJECT,
      }}
      views={
        responderQueue || onAssigned ? (
          <ViewTabs
            views={[
              { id: 'mine', label: 'My reports', href: scopeHref('mine') },
              { id: 'assigned', label: 'Assigned to my teams', href: scopeHref('assigned') },
            ]}
            activeId={onAssigned ? 'assigned' : 'mine'}
            onSelect={(id) =>
              void navigate({
                search: id === 'assigned' ? { scope: 'assigned' } : {},
                replace: true,
                resetScroll: false,
              })
            }
          />
        ) : undefined
      }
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
          basePath: scopeHref(onAssigned ? 'assigned' : 'mine'),
          viewer: onAssigned ? 'admin' : 'reporter',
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
          ) : (
            <>
              <p>You haven&rsquo;t reported anything yet.</p>
              <p>
                Click <strong>Report a problem</strong> above, in the rail, or in your account menu
                to file one.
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
          error={detail.isError ? detail.error.message : null}
          composer={composer}
          viewer={detail.data?.triage ? 'admin' : 'reporter'}
          adminPanel={
            detail.data?.triage ? (
              <IssueResponderPanel
                detail={detail.data}
                triage={detail.data.triage}
                onReassign={(to, reason, version) => reassign.mutate({ to, reason, version })}
                reassigning={reassign.isPending}
                onResolve={(note, version) => resolve.mutate({ note, version })}
                resolving={resolve.isPending}
              />
            ) : null
          }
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
