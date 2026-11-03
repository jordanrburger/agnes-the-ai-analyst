import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useEffect } from 'react'
import { IndexPage } from '../../patterns'
import { firstTabWithNeeds, useKnowledgeNeeds } from '../../features/knowledge/needsYou'
import {
  KNOWLEDGE_HEADER,
  knowledgePath,
  knowledgeTabs,
  useKnowledgeViews,
} from '../../features/knowledge/tabs'

export const Route = createFileRoute('/knowledge/')({
  component: KnowledgeIndexRoute,
})

const SETTLE_MS = 1500

function KnowledgeIndexRoute() {
  const { bootstrap } = Route.useRouteContext()
  const navigate = useNavigate()
  const needs = useKnowledgeNeeds()
  const tabs = knowledgeTabs(bootstrap)
  const known = tabs.every((tab) => needs[tab] !== undefined)
  const target = firstTabWithNeeds(needs, tabs)
  useEffect(() => {
    if (known) {
      void navigate({ to: knowledgePath(target), replace: true })
      return
    }
    const timer = window.setTimeout(
      () => void navigate({ to: knowledgePath(target), replace: true }),
      SETTLE_MS,
    )
    return () => window.clearTimeout(timer)
  }, [known, target, navigate])
  const views = useKnowledgeViews('definitions')
  return (
    <IndexPage
      header={KNOWLEDGE_HEADER}
      viewsModel={views}
      chrome="full"
      search={{
        label: 'Search Knowledge',
        value: '',
        onChange: () => undefined,
        searchText: () => [],
      }}
      query={{ data: undefined, isPending: true, isError: false, error: null }}
      body={{
        columns: [{ id: 'name', header: 'Name', cell: () => null }],
        rowKey: () => '',
        messages: {
          loading: 'Opening Knowledge',
          empty: 'Nothing here yet',
          failed: 'Knowledge could not load.',
        },
      }}
    />
  )
}
