import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeMapBody } from '../../features/knowledge/KnowledgeMapBody'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/knowledge/map')({
  component: KnowledgeMapRoute,
})

function KnowledgeMapRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  return (
    <IndexPage
      header={knowledgeHeader('map')}
      nav={knowledgeNav(api, bootstrap)}
      sections={<KnowledgeMapBody api={api} bootstrap={bootstrap} />}
    />
  )
}
