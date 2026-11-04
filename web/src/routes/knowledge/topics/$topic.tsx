import { createFileRoute } from '@tanstack/react-router'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { useCuratorReview } from '../../../features/knowledge/curatorReview'
import { useDecisionRights } from '../../../features/knowledge/decisionRights'
import { useReportOrAsk } from '../../../features/knowledge/ReportOrAsk'
import { TopicItemPanel } from '../../../features/knowledge/TopicItemPanel'
import {
  TOPIC_FAILED,
  TOPIC_NOT_FOUND,
  topicAside,
  topicHeader,
  topicSections,
  useTopicPage,
} from '../../../features/knowledge/TopicPage'
import type { Topic } from '../../../features/knowledge/topics'
import { DetailPage } from '../../../patterns'

export const Route = createFileRoute('/knowledge/topics/$topic')({
  validateSearch: (raw: Record<string, unknown>): { sel?: string } =>
    typeof raw.sel === 'string' && raw.sel !== '' ? { sel: raw.sel } : {},
  component: TopicRoute,
})

function TopicRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { topic } = Route.useParams()
  const { sel } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { query, usedFor, actions, role, topics } = useTopicPage(api, bootstrap, topic)
  const report = useReportOrAsk(api)
  const review = useCuratorReview(api, role !== null && role !== 'member')
  const rights = useDecisionRights(api, bootstrap.switches?.company_decisions !== false)
  return (
    <DetailPage<Topic>
      query={query}
      nav={knowledgeNav(api, bootstrap)}
      header={(t) => topicHeader(t, report.open, { canRecord: rights.canRecordIn(t.area) })}
      sections={(t) => topicSections(t, { actions, report: report.open, usedFor, review })}
      aside={(t) => topicAside(t, topics)}
      loading="Gathering this topic"
      failed={TOPIC_FAILED}
      notFound={TOPIC_NOT_FOUND}
    >
      <TopicItemPanel
        topic={query.data}
        sel={sel}
        onSelect={(next) =>
          void navigate({
            search: next ? { sel: next } : {},
            replace: next === undefined,
            resetScroll: false,
          })
        }
        api={api}
        bootstrap={bootstrap}
        memoryActions={actions}
        role={role}
        usedFor={usedFor}
        report={report.open}
        review={review}
      />
      {review.dialogs}
      {report.dialog}
      {actions.dialog}
    </DetailPage>
  )
}
