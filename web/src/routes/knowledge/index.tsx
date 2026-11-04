import { createFileRoute } from '@tanstack/react-router'
import { useKnowledgeHome } from '../../features/knowledge/KnowledgeHome'
import { LandingPage } from '../../patterns/LandingPage'

export const Route = createFileRoute('/knowledge/')({
  component: KnowledgeIndexRoute,
})

function KnowledgeIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { title, aside, lead, hero, body } = useKnowledgeHome(api, bootstrap)
  return (
    <LandingPage title={title} aside={aside} lead={lead} hero={hero}>
      {body}
    </LandingPage>
  )
}
