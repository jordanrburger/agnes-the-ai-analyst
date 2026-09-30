import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import { ExclusiveFacetFilter, IndexPage, type ExclusiveFacet } from '../../patterns'
import { issuesApi } from '../../features/issues/api'
import { issueColumns } from '../../features/issues/columns'
import type { IssueQueueRow, IssueQueueStatus } from '../../features/issues/types'

// Built and tested but not yet flipped (web/spa-routes.json keeps this path
// `spa: false`; app/web/templates/admin_issues.html still serves
// production). LIST ONLY: the detail drawer, reply, resolve and the
// external-tracker unlink action stay on the Jinja twin — see
// issueDetailHref in features/issues/columns.tsx.
const SUBJECT = 'Everything reported from inside the product, across every reporter.'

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

const QUERY_BASE = ['admin-issues'] as const

export const Route = createFileRoute('/admin/issues')({
  component: AdminIssuesRoute,
})

function AdminIssuesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => issuesApi(api), [api])
  const toast = useAppToast()
  const [status, setStatus] = useState<IssueQueueStatus>('active')

  const issues = useQuery({
    queryKey: [...QUERY_BASE, status],
    queryFn: () => client.list(status),
  })

  useEffect(() => {
    if (issues.error) toast('Failed to load: ' + issues.error.message, 'error')
  }, [issues.error, toast])

  // Instance-wide, like the legacy page (`_support_tracker_categorizes`, which
  // the list endpoint now reports) — so the column does not appear and vanish
  // as the status tab changes. Only a server too old to report it falls back
  // to the rows in view.
  const rows = issues.data?.rows
  const showCategory =
    issues.data?.categorizes ?? (rows ?? []).some((r) => Boolean(r.external_category))

  return (
    <IndexPage
      header={{
        eyebrow: `${bootstrap.instance.brand || 'Agnes'} Content`,
        title: 'Issue reports',
        subtitle: SUBJECT,
      }}
      filter={
        <ExclusiveFacetFilter
          facet={STATUS_FACET}
          value={status}
          onChange={(next) => setStatus(next as IssueQueueStatus)}
        />
      }
      query={{
        data: rows,
        isPending: issues.isPending,
        isError: issues.isError,
        error: issues.error,
      }}
      body={{
        columns: issueColumns(showCategory),
        rowKey: (r: IssueQueueRow) => r.id,
        tableExtraClassName: 'iss-table',
        messages: {
          loading: 'Loading reports…',
          empty: 'No reports.',
          failed: issues.error ? 'Failed to load: ' + issues.error.message : undefined,
        },
      }}
    />
  )
}
