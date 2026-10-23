import { createFileRoute } from '@tanstack/react-router'
import { ViewerPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { useArtifactViewer } from '../../../features/artifact-viewer/useArtifactViewer'

export const Route = createFileRoute('/artifacts/$artifact_id/')({
  component: ArtifactViewerRoute,
})

function ArtifactViewerRoute() {
  const { artifact_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const { page, overlays } = useArtifactViewer(api, bootstrap, artifact_id)
  return (
    <ViewerPage
      {...page}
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
