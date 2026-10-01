import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { DetailPage, StateView } from '../../../patterns'
import { semanticObjectApi } from '../../../features/semantic-object-detail/api'
import { modelHref } from '../../../features/semantic-object-detail/links'
import { objectNotes } from '../../../features/semantic-object-detail/notes'
import { asideSections, mainSections } from '../../../features/semantic-object-detail/sections'
import type {
  ObjectDetailSearch,
  SemanticObjectDetail,
} from '../../../features/semantic-object-detail/types'

function validateSearch(raw: Record<string, unknown>): ObjectDetailSearch {
  const model_id = raw.model_id == null ? undefined : String(raw.model_id)
  return model_id ? { model_id } : {}
}

export const Route = createFileRoute('/semantic-layer/$slug/$')({
  validateSearch,
  component: SemanticObjectDetailRoute,
})

function SemanticObjectDetailRoute() {
  const { slug, _splat } = Route.useParams()
  const search = validateSearch(Route.useSearch())
  const { api, bootstrap } = Route.useRouteContext()
  const client = semanticObjectApi(api)
  const object_id = _splat ?? ''

  const query = useQuery({
    queryKey: ['semantic-object', slug, object_id, search],
    queryFn: () => client.get(slug, object_id, search),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.object_name} — ${query.data.model_name} — Definitions — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<SemanticObjectDetail>
      query={query}
      header={(detail) => ({
        eyebrow: detail.object_type_label,
        title: detail.object_name,
        subtitle: detail.description || undefined,
        back: {
          href: modelHref(detail.slug, detail.back_tab, search.model_id),
          label: detail.model_name,
        },
      })}
      notes={(detail) => objectNotes(detail, search.model_id)}
      sections={mainSections(search.model_id)}
      aside={asideSections(bootstrap.user.is_admin, search.model_id)}
      loading={<StateView state="loading" message="Loading…" />}
      failed={<StateView state="failed" message="Failed to load this object." />}
      notFound={<StateView state="not_found" message="This object no longer exists." />}
    />
  )
}
