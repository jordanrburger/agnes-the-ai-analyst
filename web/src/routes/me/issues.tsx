import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import { ExclusiveFacetFilter, IndexPage, type ExclusiveFacet } from '../../patterns'
import { issuesApi } from '../../features/issues/api'
import { issueColumns } from '../../features/issues/columns'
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

const ISSUE_REPORTED_EVENT = 'agnes:issue-reported'

export const Route = createFileRoute('/me/issues')({
  component: MyIssuesRoute,
})

function MyIssuesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const toast = useAppToast()
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<IssueQueueStatus>('active')

  const issues = useQuery({
    queryKey: [...QUERY_BASE, status],
    queryFn: () => client.mine(status),
  })

  const categorizes = issues.data?.categorizes
  const everything = useQuery({
    queryKey: [...QUERY_BASE, 'all'],
    queryFn: () => client.mine('all'),
    enabled: issues.isSuccess && categorizes == null,
  })

  useEffect(() => {
    const refresh = () => queryClient.invalidateQueries({ queryKey: QUERY_BASE })
    window.addEventListener(ISSUE_REPORTED_EVENT, refresh)
    return () => window.removeEventListener(ISSUE_REPORTED_EVENT, refresh)
  }, [queryClient])

  useEffect(() => {
    if (issues.error) toast('Failed to load: ' + issues.error.message, 'error')
  }, [issues.error, toast])

  const rows = issues.data?.rows
  const showCategory =
    categorizes ?? (everything.data?.rows ?? rows ?? []).some((r) => Boolean(r.external_category))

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
          basePath: '/_legacy/me/issues',
          showReporter: false,
        }),
        rowKey: (r: IssueQueueRow) => r.id,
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
    />
  )
}
