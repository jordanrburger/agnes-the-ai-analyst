import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { useReviewItems } from '../../features/knowledge/reviewItems'
import { IndexPage, StateView } from '../../patterns'

export const Route = createFileRoute('/knowledge/')({
  component: BrainEntryRoute,
})

function BrainEntryRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const navigate = Route.useNavigate()
  const review = useReviewItems()
  const target = review.items.length > 0 ? '/knowledge/review' : '/knowledge/topics'
  useEffect(() => {
    if (!review.pending) void navigate({ to: target, replace: true })
  }, [review.pending, target, navigate])
  return (
    <IndexPage
      header={{ title: 'Brain' }}
      nav={knowledgeNav(api, bootstrap)}
      sections={<StateView state="loading" message="Opening Brain" />}
    />
  )
}
