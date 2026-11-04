import { createFileRoute } from '@tanstack/react-router'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { useMetricApproval } from '../../../features/knowledge/MetricApproval'
import { useReportOrAsk } from '../../../features/knowledge/ReportOrAsk'
import { DetailPage } from '../../../patterns'
import {
  DEFINITION_FAILED,
  DEFINITION_NOT_FOUND,
  definitionAsideSections,
  definitionHeader,
  definitionSections,
  useDefinitionPage,
} from '../../../features/knowledge/DefinitionPage'
import type { DefinitionRow } from '../../../features/knowledge/definitions'

export const Route = createFileRoute('/knowledge/definitions/$')({
  component: DefinitionRoute,
})

function DefinitionRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { _splat } = Route.useParams()
  const { query, ctx } = useDefinitionPage(api, bootstrap, _splat ?? '')
  const report = useReportOrAsk(api)
  const approval = useMetricApproval(
    api,
    query.data?.kind === 'metric' ? query.data.id : null,
  )
  return (
    <DetailPage<DefinitionRow>
      query={query}
      nav={knowledgeNav(api, bootstrap)}
      header={(r) => definitionHeader(r, bootstrap.user.is_admin, report.open)}
      sections={(r) => [
        ...definitionSections(r, ctx(r, report.open)),
        ...(approval.section ? [approval.section] : []),
      ]}
      aside={(r) => definitionAsideSections(r, bootstrap.user.id)}
      loading="Loading definition"
      failed={DEFINITION_FAILED}
      notFound={DEFINITION_NOT_FOUND}
    >
      {report.dialog}
      {approval.guard}
    </DetailPage>
  )
}
