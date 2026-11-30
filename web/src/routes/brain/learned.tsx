import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useLearnedPage } from '../../features/brain-learned/useLearnedPage'
import type { Learned } from '../../features/brain-learned/api'
import { DetailPage } from '../../patterns'

type LearnedSearch = { view?: 'refused'; event?: string }

export const Route = createFileRoute('/brain/learned')({
  validateSearch: (raw: Record<string, unknown>): LearnedSearch => ({
    view: raw.view === 'refused' ? 'refused' : undefined,
    event: typeof raw.event === 'string' && raw.event ? raw.event : undefined,
  }),
  component: BrainLearnedRoute,
})

function BrainLearnedRoute() {
  const { event } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()

  useEffect(() => {
    document.title = `What the Brain learned — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const { page, dialog } = useLearnedPage(api, {
    selected: event ?? null,
    onSelect: (id) =>
      void navigate({
        search: (prev) => ({ ...prev, event: id ?? undefined }),
        replace: true,
        resetScroll: false,
      }),
    navigate: (href) => void navigate({ href }),
  })
  return <DetailPage<Learned> {...page}>{dialog}</DetailPage>
}
