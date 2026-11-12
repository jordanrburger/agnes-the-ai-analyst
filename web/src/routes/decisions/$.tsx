import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { DetailPage, StateView } from '../../patterns'
import { useDecisionActions } from '../../features/decisions/actions'
import { decisionsApi } from '../../features/decisions/api'
import { BindingNote, ProvenanceSection, StatementSection } from '../../features/decisions/sections'
import { statusBadge } from '../../features/decisions/status'
import { DECISIONS_PATH, type Decision } from '../../features/decisions/types'
import { knowledgeStatus } from '../../features/knowledge/KnowledgeStatus'
import { decisionMark, NO_AREA } from '../../features/knowledge/decisionGroups'
import { OpenReports } from '../../features/knowledge/OpenReports'
import {
  askAboutDecisionItem,
  decisionTarget,
  decisionWaiting,
} from '../../features/knowledge/DecisionBody'
import { pageActions, ReportFooter, WaitingOnYou } from '../../features/knowledge/panelParts'
import { useReportOrAsk } from '../../features/knowledge/ReportOrAsk'
import { knowledgeOn, useKnowledgeBack } from '../../features/knowledge/tabs'

export const Route = createFileRoute('/decisions/$')({
  component: DecisionDetailRoute,
})

function DecisionDetailRoute() {
  const decisionsBack = useKnowledgeBack('decisions', DECISIONS_PATH)
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionsApi(api), [api])
  const { _splat } = Route.useParams()
  const id = _splat ?? ''

  const query = useQuery({
    queryKey: ['decisions', 'detail', id],
    queryFn: () => client.detail(id),
  })

  const actions = useDecisionActions(client, query.data, bootstrap.user.id)
  const report = useReportOrAsk(api)
  const reportable = knowledgeOn(bootstrap)

  return (
    <DetailPage<Decision>
      query={query}
      header={(row) => ({
        eyebrow: reportable ? undefined : 'Decision',
        title: row.title,
        back: decisionsBack,
        subtitle: reportable ? (row.domain_name ?? NO_AREA) : undefined,
        status: reportable
          ? knowledgeStatus(decisionMark(row, true, bootstrap.user.id))
          : statusBadge(row),
        ...pageActions({
          primary: actions.primaryAction,
          menu: actions.menu,
          onAsk: () => askAboutDecisionItem('decision', row.title),
          report: reportable ? report.open : undefined,
          target: decisionTarget(row),
          link: window.location.href,
        }),
      })}
      notes={(row) => (
        <>
          {reportable ? <OpenReports api={api} target={decisionTarget(row)} /> : null}
          {reportable && decisionWaiting(row, bootstrap.user.id) ? (
            <WaitingOnYou>{decisionWaiting(row, bootstrap.user.id)}</WaitingOnYou>
          ) : null}
          <BindingNote row={row} />
        </>
      )}
      sections={(row) => [
        {
          id: 'statement',
          title: 'Decision',
          body: (
            <>
              <StatementSection row={row} />
              <ReportFooter
                report={reportable ? report.open : undefined}
                target={decisionTarget(row)}
              />
            </>
          ),
        },
      ]}
      aside={(row) => [
        {
          id: 'details',
          title: 'Details',
          body: <ProvenanceSection row={row} viewerId={bootstrap.user.id} />,
        },
      ]}
      loading="Loading decision…"
      failed={<StateView state="failed" message="Failed to load this decision." />}
      notFound={
        <StateView state="not_found" message="This decision does not exist or you cannot see it." />
      }
    >
      {actions.dialog}
      {report.dialog}
    </DetailPage>
  )
}
