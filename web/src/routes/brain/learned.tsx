import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { brandNames } from '../../brand'
import {
  LEARNED_COPY,
  learnedChart,
  learnedLead,
  useLearnedPage,
} from '../../features/brain-learned/useLearnedPage'
import { LoadFailed } from '../../patterns'
import { LandingPage, LandingSkeletonRows } from '../../patterns/LandingPage'
import { useValidatedSearch } from '../../useValidatedSearch'

type LearnedSearch = { view?: 'refused'; event?: string; page?: number }

export const Route = createFileRoute('/brain/learned')({
  validateSearch: (raw: Record<string, unknown>): LearnedSearch => ({
    view: raw.view === 'refused' ? 'refused' : undefined,
    event: typeof raw.event === 'string' && raw.event ? raw.event : undefined,
    page: Number(raw.page) > 1 ? Math.trunc(Number(raw.page)) : undefined,
  }),
  component: BrainLearnedRoute,
})

function BrainLearnedRoute() {
  const { event, page } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const brand = brandNames(bootstrap.instance).short

  const shownPage = useRef(page)
  useEffect(() => {
    if (shownPage.current === page) return
    shownPage.current = page
    if (event)
      void navigate({
        search: (prev) => ({ ...prev, event: undefined }),
        replace: true,
        resetScroll: false,
      })
  }, [page, event, navigate])

  useEffect(() => {
    document.title = `${LEARNED_COPY.title} — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const { query, blocks, dialog } = useLearnedPage(api, {
    selected: event ?? null,
    page: page ?? 1,
    brand,
    onSelect: (id) =>
      void navigate({
        search: (prev) => ({ ...prev, event: id ?? undefined }),
        replace: true,
        resetScroll: false,
      }),
    navigate: (href) => void navigate({ href }),
  })
  const data = query.data
  return (
    <LandingPage
      title={LEARNED_COPY.title}
      eyebrow={LEARNED_COPY.eyebrow}
      lead={data ? learnedLead(data, brand) : undefined}
      hero={data ? learnedChart(data) : undefined}
      still
    >
      {data ? (
        blocks(data)
      ) : query.isError ? (
        <LoadFailed what="what the Brain learned" query={query} />
      ) : (
        <LandingSkeletonRows rows={6} />
      )}
      {dialog}
    </LandingPage>
  )
}
