import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { EditorPage } from '../../../features/artifact-editor/EditorPage'

export const Route = createFileRoute('/artifacts/edit/$working_copy_id')({
  remountDeps: ({ params }) => params.working_copy_id,
  component: ArtifactEditorRoute,
})

function ArtifactEditorRoute() {
  const { working_copy_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  useEffect(() => {
    document.title = `Edit document — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])
  return (
    <EditorPage
      client={api}
      workingCopyId={working_copy_id}
      userId={bootstrap.user.id ?? ''}
      stay={new URLSearchParams(window.location.search).get('stay') === '1'}
    />
  )
}
