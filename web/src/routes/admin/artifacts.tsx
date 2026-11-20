import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  SECTIONS,
  WINDOWS,
  adminArtifactsApi,
  type AttentionSection,
  type SectionId,
  type WindowDays,
} from '../../features/admin-artifacts/api'
import { TryAgain, overviewSections } from '../../features/admin-artifacts/sections'
import { DetailPage, StateView } from '../../patterns'

type ArtifactsSearch = { section?: SectionId; window?: WindowDays }

export const Route = createFileRoute('/admin/artifacts')({
  validateSearch: (raw: Record<string, unknown>): ArtifactsSearch => ({
    section: SECTIONS.find((value) => value === raw.section),
    window: WINDOWS.find((value) => value === Number(raw.window)),
  }),
  component: AdminArtifactsRoute,
})

function AdminArtifactsRoute() {
  const { window = 30 } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['admin-artifacts', 'attention', window],
    queryFn: () => adminArtifactsApi(api).section('attention', window),
  })

  useEffect(() => {
    document.title = `Artifacts — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<AttentionSection>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Artifacts',
        subtitle:
          'How artifacts are used, exposed and rendered on this instance. Owners, sizes, states and counts only, never content; a title shows only where Artifact handover would show it.',
      })}
      sections={() =>
        overviewSections({
          api,
          window,
          onWindowChange: (value) =>
            void navigate({
              search: (prev) => ({ ...prev, window: value }),
              replace: true,
              resetScroll: false,
            }),
        })
      }
      wide
      loading="Loading the artifacts overview…"
      failed={
        <StateView
          state="failed"
          message="The artifacts overview could not be loaded."
          action={<TryAgain onRetry={() => void query.refetch()} />}
        />
      }
      notFound={
        <StateView state="not_found" message="Artifacts are not available on this instance." />
      }
    />
  )
}
