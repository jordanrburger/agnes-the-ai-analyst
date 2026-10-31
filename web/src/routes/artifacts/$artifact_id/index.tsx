import { createFileRoute } from '@tanstack/react-router'
import { DetailPage } from '../../../patterns'
import {
  useArtifactDetailPage,
  type ArtifactDetailSearch,
  type ArtifactPage,
} from '../../../features/artifact-detail/useArtifactDetailPage'

export const Route = createFileRoute('/artifacts/$artifact_id/')({
  validateSearch: (raw: Record<string, unknown>): ArtifactDetailSearch => ({
    ...(typeof raw.collection === 'string' && raw.collection.length <= 200
      ? { collection: raw.collection }
      : {}),
    ...(typeof raw.page === 'string' && raw.page.length <= 200 ? { page: raw.page } : {}),
    ...(typeof raw.return === 'string' ? { return: raw.return } : {}),
    ...(raw.edit === 1 || raw.edit === '1' || raw.edit === true ? { edit: true } : {}),
  }),
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactDetailRoute,
})

function ArtifactDetailRoute() {
  const { artifact_id } = Route.useParams()
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const page = useArtifactDetailPage(
    api,
    artifact_id,
    search,
    bootstrap.instance.brand_short || 'Agnes',
    bootstrap.instance.name,
  )
  return <DetailPage<ArtifactPage> {...page} />
}
