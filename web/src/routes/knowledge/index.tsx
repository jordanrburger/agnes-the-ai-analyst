import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useBrainHomePage } from '../../features/knowledge/brainHome'
import { brainHomeOn } from '../../features/knowledge/brainHomeSwitch'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { useReviewItems } from '../../features/knowledge/reviewItems'
import { DetailPage, IndexPage, StateView } from '../../patterns'

export const Route = createFileRoute('/knowledge/')({
  component: BrainEntryRoute,
})

function BrainEntryRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const navigate = Route.useNavigate()
  const home = brainHomeOn(bootstrap)
  const page = useBrainHomePage(api, bootstrap)
  const review = useReviewItems()
  const target = review.items.length > 0 ? '/knowledge/review' : '/knowledge/topics'
  useEffect(() => {
    if (!home && !review.pending) void navigate({ to: target, replace: true })
  }, [home, review.pending, target, navigate])
  if (home) return <DetailPage {...page} nav={knowledgeNav(api, bootstrap)} />
  return (
    <IndexPage
      header={{ title: 'Brain' }}
      nav={knowledgeNav(api, bootstrap)}
      sections={<StateView state="loading" message="Opening Brain" />}
    />
  )
}
