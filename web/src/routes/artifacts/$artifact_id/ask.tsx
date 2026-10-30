import { createFileRoute } from '@tanstack/react-router'
import { DetailPage } from '../../../patterns'
import {
  useArtifactAskPage,
  type ArtifactAskContext,
} from '../../../features/artifact-ask/useArtifactAskPage'

type AskSearch = { v?: number }

export const Route = createFileRoute('/artifacts/$artifact_id/ask')({
  validateSearch: (raw: Record<string, unknown>): AskSearch =>
    Number.isInteger(Number(raw.v)) && Number(raw.v) > 0 ? { v: Number(raw.v) } : {},
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactAskRoute,
})

function ArtifactAskRoute() {
  const { artifact_id } = Route.useParams()
  const { v } = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const page = useArtifactAskPage(
    api,
    artifact_id,
    v,
    bootstrap.instance.brand_short || 'Agnes',
    bootstrap.instance.name,
  )
  return <DetailPage<ArtifactAskContext> {...page} />
}
