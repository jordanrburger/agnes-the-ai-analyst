import { createFileRoute } from '@tanstack/react-router'
import {
  collectionPath,
  collectionViewHints,
  readerVersion,
} from '../../../features/artifact-detail/model'
import { DetailPage } from '../../../patterns'
import {
  useArtifactDetailPage,
  type ArtifactDetailSearch,
  type ArtifactPage,
} from '../../../features/artifact-detail/useArtifactDetailPage'

export const Route = createFileRoute('/artifacts/$artifact_id/')({
  validateSearch: (raw: Record<string, unknown>): ArtifactDetailSearch => ({
    ...(() => {
      const path = collectionPath(raw.collection, raw.collection_path)
      return path.length
        ? {
            collection: path.at(-1),
            ...(typeof raw.collection_path === 'string' ? { collection_path: path.join(',') } : {}),
            ...collectionViewHints(raw),
          }
        : {}
    })(),
    ...(['overview', 'connections', 'settings'].includes(String(raw.view))
      ? { view: raw.view as ArtifactDetailSearch['view'] }
      : {}),
    ...(readerVersion(raw.version) ? { version: readerVersion(raw.version) } : {}),
    ...(typeof raw.page === 'string' &&
    /^[A-Za-z0-9_-]{1,128}$/.test(raw.page) &&
    readerVersion(raw.page_version)
      ? { page_version: readerVersion(raw.page_version) }
      : {}),
    ...(typeof raw.page === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(raw.page)
      ? { page: raw.page }
      : {}),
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
