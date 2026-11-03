import { createFileRoute } from '@tanstack/react-router'
import { useReportOrAsk } from '../../../features/knowledge/ReportOrAsk'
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
  component: TopicRoute,
})

function TopicRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { topic } = Route.useParams()
  const { query, usedFor, actions } = useTopicPage(api, bootstrap, topic)
  const report = useReportOrAsk(api)
  return (
    <DetailPage<Topic>
      query={query}
      header={(t) => topicHeader(t, report.open)}
      sections={(t) => topicSections(t, { actions, report: report.open, usedFor })}
      aside={(t) => topicAside(t)}
      loading="Gathering this topic"
      failed={TOPIC_FAILED}
      notFound={TOPIC_NOT_FOUND}
    >
      {report.dialog}
      {actions.dialog}
    </DetailPage>
  )
}
