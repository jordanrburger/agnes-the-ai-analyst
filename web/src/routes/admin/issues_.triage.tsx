import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { issueTriageApi, type TriageHealth } from '../../features/admin-issue-triage/api'
import { triageSections } from '../../features/admin-issue-triage/sections'
import { DetailPage, Note, StateView } from '../../patterns'

export const Route = createFileRoute('/admin/issues_/triage')({
  component: AdminIssueTriageRoute,
})

function AdminIssueTriageRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['admin-issue-triage-health'],
    queryFn: () => issueTriageApi(api).health(),
    refetchInterval: 60_000,
  })

  return (
    <DetailPage<TriageHealth>
      query={query}
      header={() => ({
        eyebrow: `${bootstrap.instance.brand || 'Agnes'} Content`,
        title: 'Issue triage',
        subtitle:
          'Who holds the open reports and for how long, how often triage was unsure or failed, and what still waits for it.',
        back: { href: '/admin/issues', label: 'Issue reports' },
      })}
      notes={(health) =>
        health.enabled ? null : (
          <Note tone="neutral">
            The triage rubric is off, so new reports go to the support tracker without triage. Turn
            it on with <code>agnes admin issue rubric set</code>.
          </Note>
        )
      }
      sections={triageSections}
      wide
      loading="Loading issue triage…"
      failed={<StateView state="failed" message="Failed to load issue triage." />}
      notFound={<StateView state="not_found" message="Issue triage is not available." />}
    />
  )
}
