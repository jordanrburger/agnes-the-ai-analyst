import { createFileRoute } from '@tanstack/react-router'
import {
  collectionPath,
  collectionViewHints,
  readerVersion,
} from '../../../features/artifact-detail/model'
import { DetailPage, ViewerPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import {
  useArtifactDetailPage,
  type ArtifactDetailSearch,
  type ArtifactPage,
} from '../../../features/artifact-detail/useArtifactDetailPage'
import { useArtifactViewer } from '../../../features/artifact-viewer/useArtifactViewer'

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
  component: ArtifactRoute,
})

function ArtifactRoute() {
  const { artifact_id } = Route.useParams()
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const viewerOn = bootstrap.artifacts?.viewer === true
  const viewer = useArtifactViewer(api, bootstrap, artifact_id, viewerOn)
  const detail = useArtifactDetailPage(
    api,
    artifact_id,
    search,
    bootstrap.instance.brand_short || 'Agnes',
    bootstrap.instance.name,
    !viewerOn,
  )
  if (viewerOn) {
    const { page, overlays } = viewer
    return (
      <ViewerPage
        {...page}
        bar={bootstrap.framed ? (entity) => ({ ...page.bar(entity), back: undefined }) : page.bar}
        loading="Loading artifact…"
        failed={
          <StateView size="page" state="failed" message="This artifact couldn’t be loaded." />
        }
        notFound={
          <StateView size="page" state="not_found" message="This artifact no longer exists." />
        }
      >
        {overlays}
      </ViewerPage>
    )
  }
  return <DetailPage<ArtifactPage> {...detail} />
}
