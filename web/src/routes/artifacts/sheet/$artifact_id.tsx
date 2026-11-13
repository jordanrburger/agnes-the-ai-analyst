import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { SheetEditorPage } from '../../../features/artifact-sheet/SheetEditorPage'

export const Route = createFileRoute('/artifacts/sheet/$artifact_id')({
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactSheetRoute,
})

function ArtifactSheetRoute() {
  const { artifact_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  useEffect(() => {
    document.title = `Edit sheet — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])
  return (
    <SheetEditorPage
      client={api}
      csrfToken={bootstrap.csrf_token}
      artifactId={artifact_id}
      settings={bootstrap.artifacts ?? {}}
    />
  )
}
