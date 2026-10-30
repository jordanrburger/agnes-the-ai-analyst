import { createFileRoute } from '@tanstack/react-router'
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
    ...(typeof raw.return === 'string' ? { return: raw.return } : {}),
    ...(raw.edit === 1 || raw.edit === '1' || raw.edit === true ? { edit: true } : {}),
  }),
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactRoute,
})

function ArtifactRoute() {
  const { bootstrap } = Route.useRouteContext()
  return bootstrap.artifacts?.viewer === true ? <ArtifactViewerRoute /> : <ArtifactDetailRoute />
}

function ArtifactViewerRoute() {
  const { artifact_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const { page, overlays } = useArtifactViewer(api, bootstrap, artifact_id)
  const bar: typeof page.bar = bootstrap.framed
    ? (entity) => ({ ...page.bar(entity), back: undefined })
    : page.bar
  return (
    <ViewerPage
      {...page}
      bar={bar}
      loading="Loading artifact…"
      failed={<StateView size="page" state="failed" message="This artifact couldn’t be loaded." />}
      notFound={
        <StateView size="page" state="not_found" message="This artifact no longer exists." />
      }
    >
      {overlays}
    </ViewerPage>
  )
}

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
