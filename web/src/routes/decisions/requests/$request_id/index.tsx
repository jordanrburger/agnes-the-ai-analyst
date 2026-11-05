import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { DetailPage, StateView } from '../../../../patterns'
import { useRequestActions } from '../../../../features/decisions/request-actions'
import {
  QuestionSection,
  RequestFacts,
  RequestNotes,
} from '../../../../features/decisions/request-sections'
import {
  decisionRequestsApi,
  REQUESTS_PATH,
  requestStatusBadge,
  type DecisionRequest,
} from '../../../../features/decisions/requests'
import { knowledgeStatus } from '../../../../features/knowledge/KnowledgeStatus'
import { NO_AREA, requestMark } from '../../../../features/knowledge/decisionGroups'
import { OpenReports } from '../../../../features/knowledge/OpenReports'
import { askAboutDecisionItem, requestWaiting } from '../../../../features/knowledge/DecisionBody'
import { pageActions, ReportFooter, WaitingOnYou } from '../../../../features/knowledge/panelParts'
import { useReportOrAsk } from '../../../../features/knowledge/ReportOrAsk'
import { knowledgeOn, useKnowledgeBack } from '../../../../features/knowledge/tabs'

export const Route = createFileRoute('/decisions/requests/$request_id/')({
  component: DecisionRequestRoute,
})

function DecisionRequestRoute() {
  const requestsBack = useKnowledgeBack('decisions', REQUESTS_PATH, 'Decision requests')
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionRequestsApi(api), [api])
  const { request_id: requestId } = Route.useParams()

  const query = useQuery({
    queryKey: ['decision-requests', 'detail', requestId],
    queryFn: () => client.detail(requestId),
  })
  const actions = useRequestActions(client, query.data, { userId: bootstrap.user.id })
  const report = useReportOrAsk(api)
  const reportable = knowledgeOn(bootstrap)

  return (
    <DetailPage<DecisionRequest>
      query={query}
      header={(row) => ({
        eyebrow: reportable ? undefined : 'Decision request',
        title: row.question,
        back: requestsBack,
        subtitle: reportable ? (row.domain_name ?? NO_AREA) : undefined,
        status: reportable
          ? knowledgeStatus(requestMark(row, true, bootstrap.user.id))
          : requestStatusBadge(row),
        ...pageActions({
          primary: actions.primaryAction,
          menu: actions.menu,
          onAsk: () => askAboutDecisionItem('request', row.question),
          report: reportable ? report.open : undefined,
          target: { type: 'decision_request', id: row.id, name: row.question },
          link: window.location.href,
        }),
      })}
      notes={(row) => (
        <>
          {reportable ? (
            <OpenReports
              api={api}
              target={{ type: 'decision_request', id: row.id, name: row.question }}
            />
          ) : null}
          {reportable && requestWaiting(row, bootstrap.user.id) ? (
            <WaitingOnYou>{requestWaiting(row, bootstrap.user.id)}</WaitingOnYou>
          ) : null}
          <RequestNotes row={row} />
        </>
      )}
      sections={(row) => [
        {
          id: 'context',
          title: 'Context',
          body: (
            <>
              <QuestionSection row={row} />
              <ReportFooter
                report={reportable ? report.open : undefined}
                target={{ type: 'decision_request', id: row.id, name: row.question }}
              />
            </>
          ),
        },
      ]}
      aside={(row) => [
        {
          id: 'details',
          title: 'Details',
          body: <RequestFacts row={row} viewerId={bootstrap.user.id} />,
        },
      ]}
      loading="Loading decision request"
      failed={<StateView state="failed" message="Failed to load this request." />}
      notFound={
        <StateView state="not_found" message="This request does not exist or you cannot see it." />
      }
    >
      {actions.dialog}
      {report.dialog}
    </DetailPage>
  )
}
