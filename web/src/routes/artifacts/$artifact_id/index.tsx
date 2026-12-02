import { createFileRoute } from '@tanstack/react-router'
import { spacePath, spaceViewHints, readerVersion } from '../../../features/artifact-detail/model'
import { artifactStatusOn } from '../../../features/artifact-detail/settings'
import { DetailPage, ViewerPage } from '../../../patterns'
import {
  useArtifactDetailPage,
  type ArtifactDetailSearch,
  type ArtifactPage,
} from '../../../features/artifact-detail/useArtifactDetailPage'
import {
  ViewerFailed,
  ViewerUnavailable,
  useArtifactViewer,
} from '../../../features/artifact-viewer/useArtifactViewer'
import { searchFlag } from '../../../searchParams'
import { SERVER_SEARCH_MAX, termParams } from '../../../patterns/listState'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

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
    ...(typeof raw.q === 'string' && raw.q.trim() ? { q: raw.q.slice(0, SERVER_SEARCH_MAX) } : {}),
    ...(searchFlag(raw.edit) ? { edit: true } : {}),
    ...termParams(raw, [
      'decisions_q',
      'pages_q',
      'space_items_q',
      'related_q',
      'references_q',
      'referenced_by_q',
    ]),
  }),
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactRoute,
})

function ArtifactRoute() {
  const { artifact_id } = Route.useParams()
  const search = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const viewerOn = bootstrap.artifacts?.viewer === true
  const viewer = useArtifactViewer(api, bootstrap, artifact_id, viewerOn, search)
  const detail = useArtifactDetailPage(
    api,
    artifact_id,
    search,
    brandNames(bootstrap.instance).short,
    bootstrap.instance.name,
    bootstrap.flags?.guards.agent_profiles !== false,
    bootstrap.artifacts?.sheets === true,
    !viewerOn,
    artifactStatusOn(bootstrap.artifacts),
  )
  if (viewerOn) {
    const { page, overlays } = viewer
    return (
      <ViewerPage
        {...page}
        bar={bootstrap.framed ? (entity) => ({ ...page.bar(entity), back: undefined }) : page.bar}
        loading="Loading artifact…"
        failed={<ViewerFailed />}
        notFound={<ViewerUnavailable back={!bootstrap.framed} />}
      >
        {overlays}
      </ViewerPage>
    )
  }
  return <DetailPage<ArtifactPage> {...detail} />
}
