import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../../patterns'
import { useStudioBuilder } from '../../../features/studio-builder/useStudioBuilder'

export const Route = createFileRoute('/admin/studio/$domain')({
  remountDeps: ({ params }) => params.domain,
  component: StudioBuilderRoute,
})

function StudioBuilderRoute() {
  const { domain } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const shell = useStudioBuilder(api, domain, bootstrap.user.is_admin, bootstrap.instance.brand)
  return <BuilderShell {...shell} />
}
