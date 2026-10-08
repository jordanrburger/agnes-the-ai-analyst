import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import { ExclusiveFacetFilter, IndexPage, SidePanel, type ExclusiveFacet } from '../../patterns'
import { useCommentComposer } from '../../features/issues/useCommentComposer'
import { issuesApi } from '../../features/issues/api'
import { issueColumns } from '../../features/issues/columns'
import {
  IssueDetailSheetBody,
  issueDetailSubtitle,
  issueDetailTitle,
} from '../../features/issues/IssueDetailSheet'
import type { IssueQueueRow, IssueQueueStatus } from '../../features/issues/types'

declare global {
  interface Window {
    AgnesIssueReport?: { open: () => void }
  }
}

const SUBJECT = 'Everything you’ve reported through “Report a problem”, and where each one stands.'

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

const LIST_REFRESH_MS = 30_000

const DETAIL_REFRESH_MS = 10_000

const ISSUE_REPORTED_EVENT = 'agnes:issue-reported'

type MyIssuesSearch = { report?: string }

function validateSearch(raw: Record<string, unknown>): MyIssuesSearch {
  return typeof raw.report === 'string' && raw.report !== '' ? { report: raw.report } : {}
}

export const Route = createFileRoute('/me/issues')({
  validateSearch,
  component: MyIssuesRoute,
})

function MyIssuesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const toast = useAppToast()
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<IssueQueueStatus>('active')
  const { report: openId } = Route.useSearch()
  const navigate = Route.useNavigate()

  const openReport = (id: string | null) => {
    void navigate({ search: id ? { report: id } : {}, replace: true })
  }

  const issues = useQuery({
    queryKey: [...QUERY_BASE, status],
    queryFn: () => client.mine(status),
    refetchInterval: LIST_REFRESH_MS,
  })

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

  const composer = useCommentComposer({
    issueId: openId,
    postComment: client.comment,
    onChanged: refresh,
    toast,
    repliesClosed: Boolean(detail.data?.external_replies_closed),
    maxUploadBytes: detail.data?.max_upload_bytes,
  })

  useEffect(() => {
    if (issues.error) toast('Failed to load: ' + issues.error.message, 'error')
  }, [issues.error, toast])

  const rows = issues.data?.rows
  const showCategory =
    issues.data?.categorizes ?? (rows ?? []).some((r) => Boolean(r.external_category))

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'My reports',
        subtitle: SUBJECT,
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
          basePath: '/me/issues',
          viewer: 'reporter',
          onOpen: (r) => openReport(r.id),
        }),
        rowKey: (r: IssueQueueRow) => r.id,
        onRowActivate: (r: IssueQueueRow) => openReport(r.id),
        tableExtraClassName: 'iss-table',
        messages: {
          loading: 'Loading…',
          empty: (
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
          error={detail.isError && !detail.data ? detail.error.message : null}
          composer={composer}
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
