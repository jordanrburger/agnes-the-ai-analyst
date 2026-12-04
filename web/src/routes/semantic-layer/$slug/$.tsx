import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { DetailPage, LoadFailed, StateView } from '../../../patterns'
import { semanticObjectApi } from '../../../features/semantic-object-detail/api'
import { objectHeader } from '../../../features/semantic-object-detail/header'
import { asideSections, mainSections } from '../../../features/semantic-object-detail/sections'
import type {
  ObjectDetailSearch,
  SemanticObjectDetail,
} from '../../../features/semantic-object-detail/types'
import { useValidatedSearch } from '../../../useValidatedSearch'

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
  const search = validateSearch(useValidatedSearch(Route))
  const { api, bootstrap } = Route.useRouteContext()
  const client = semanticObjectApi(api)
  const object_id = _splat ?? ''

  const query = useQuery({
    queryKey: ['semantic-object', slug, object_id, search],
    queryFn: () => client.get(slug, object_id, search),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.object_name} — ${query.data.model_name} — Semantic layer — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<SemanticObjectDetail>
      query={query}
      nav={knowledgeNav(api, bootstrap)}
      header={(detail) => objectHeader(detail, bootstrap.user.is_admin, search.model_id)}
      sections={mainSections(search.model_id)}
      aside={asideSections}
      loading="Loading…"
      failed={<LoadFailed what="this object" query={query} />}
      notFound={<StateView state="not_found" message="This object no longer exists." />}
    />
  )
}
