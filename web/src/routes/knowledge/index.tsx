import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeHelp } from '../../features/knowledge/KnowledgeHelp'
import { KnowledgeHomeBody } from '../../features/knowledge/KnowledgeHome'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/knowledge/')({
  component: KnowledgeIndexRoute,
})

function KnowledgeIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  return (
    <IndexPage
      header={{
        title: 'Knowledge',
        subtitle: 'What your company agreed, what Agnes learned, and the data it reads.',
        help: <KnowledgeHelp />,
      }}
      nav={knowledgeNav(api, bootstrap)}
      sections={<KnowledgeHomeBody api={api} bootstrap={bootstrap} />}
    />
  )
}
