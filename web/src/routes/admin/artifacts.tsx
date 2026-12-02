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
import { INVENTORY_TAB, inventoryOrder } from '../../features/admin-artifacts/inventory'
import { TryAgain, overviewSections } from '../../features/admin-artifacts/sections'
import { DetailPage, StateView, type FacetSelection } from '../../patterns'
import { listSearch } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

type TableSearch = { [key: `${string}_q`]: string | undefined }

type ArtifactsSearch = {
  section?: SectionId | typeof INVENTORY_TAB
  window?: WindowDays
  page?: number
  q?: string
  inv_f?: Record<string, string[]>
  inv_order?: string
} & TableSearch

function tableSearch(raw: Record<string, unknown>): TableSearch {
  const out: TableSearch = {}
  for (const [key, value] of Object.entries(raw)) {
    if (key.endsWith('_q') && typeof value === 'string' && value.trim())
      out[key as `${string}_q`] = value.slice(0, 200)
  }
  return out
}

export const Route = createFileRoute('/admin/artifacts')({
  validateSearch: (raw: Record<string, unknown>): ArtifactsSearch => ({
    ...tableSearch(raw),
    section:
      raw.section === INVENTORY_TAB
        ? INVENTORY_TAB
        : SECTIONS.find((value) => value === raw.section),
    window: WINDOWS.find((value) => value === Number(raw.window)),
    page: Number.isInteger(Number(raw.page)) && Number(raw.page) > 1 ? Number(raw.page) : undefined,
    q: typeof raw.q === 'string' && raw.q.trim() ? raw.q.slice(0, 200) : undefined,
    inv_f: listSearch({ f: raw.inv_f }).f,
    inv_order: inventoryOrder(raw.inv_order),
  }),
  component: AdminArtifactsRoute,
})

function AdminArtifactsRoute() {
  const search = useValidatedSearch(Route)
  const { window = 30, page = 1, q = '' } = search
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
          'How artifacts are used, exposed and rendered on this instance: owners, sizes, states and counts, never content. Inventory lists every artifact with its title; elsewhere a title shows only where an admin may already see the artifact.',
      })}
      sections={() =>
        overviewSections({
          api,
          window,
          page,
          q,
          onQueryChange: (next) =>
            void navigate({
              search: (prev) => ({ ...prev, q: next || undefined, page: undefined }),
              replace: true,
              resetScroll: false,
            }),
          onPageChange: (next) =>
            void navigate({
              search: (prev) => ({ ...prev, page: next > 1 ? next : undefined }),
              replace: true,
              resetScroll: false,
            }),
          inventory: {
            api,
            window,
            q: search.inv_q ?? '',
            filters: search.inv_f ?? {},
            order: search.inv_order ?? '',
            onQueryChange: (next) =>
              void navigate({
                search: (prev) => ({ ...prev, inv_q: next || undefined }),
                replace: true,
                resetScroll: false,
              }),
            onFiltersChange: (next: FacetSelection) => {
              const kept = Object.entries(next).filter(([, values]) => values.length > 0)
              void navigate({
                search: (prev) => ({
                  ...prev,
                  inv_f:
                    kept.length > 0
                      ? Object.fromEntries(kept.map(([k, v]) => [k, [...v]]))
                      : undefined,
                }),
                replace: true,
                resetScroll: false,
              })
            },
            onOrderChange: (next) =>
              void navigate({
                search: (prev) => ({ ...prev, inv_order: inventoryOrder(next) }),
                replace: true,
                resetScroll: false,
              }),
          },
          onWindowChange: (value) =>
            void navigate({
              search: (prev) => ({ ...prev, window: value, page: undefined }),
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
