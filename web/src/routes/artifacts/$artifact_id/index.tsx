import { createFileRoute } from '@tanstack/react-router'
import { spacePath, spaceViewHints, readerVersion } from '../../../features/artifact-detail/model'
import { DetailPage } from '../../../patterns'
import {
  useArtifactDetailPage,
  type ArtifactDetailSearch,
  type ArtifactPage,
} from '../../../features/artifact-detail/useArtifactDetailPage'
import { searchFlag } from '../../../searchParams'

export const Route = createFileRoute('/artifacts/$artifact_id/')({
  validateSearch: (raw: Record<string, unknown>): ArtifactDetailSearch => ({
    ...(() => {
      const path = spacePath(raw.space, raw.space_path)
      return path.length
        ? {
            space: path.at(-1),
            ...(typeof raw.space_path === 'string' ? { space_path: path.join(',') } : {}),
            ...spaceViewHints(raw),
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
    ...(searchFlag(raw.edit) ? { edit: true } : {}),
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
    bootstrap.flags?.guards.agent_profiles !== false,
  )
  return <DetailPage<ArtifactPage> {...page} />
}
