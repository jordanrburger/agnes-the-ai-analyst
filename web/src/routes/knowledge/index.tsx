import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeHelp } from '../../features/knowledge/KnowledgeHelp'
import { KnowledgeHome } from '../../features/knowledge/KnowledgeHome'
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
        subtitle:
          'What your company agreed, what Agnes learned, and the data and documents it reads.',
        help: <KnowledgeHelp />,
      }}
      sections={<KnowledgeHome api={api} bootstrap={bootstrap} />}
    />
  )
}
