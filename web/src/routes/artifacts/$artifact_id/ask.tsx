import { createFileRoute } from '@tanstack/react-router'
import { DetailPage } from '../../../patterns'
import {
  useArtifactAskPage,
  type ArtifactAskContext,
} from '../../../features/artifact-ask/useArtifactAskPage'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

type AskSearch = { v?: number }

export const Route = createFileRoute('/artifacts/$artifact_id/ask')({
  validateSearch: (raw: Record<string, unknown>): AskSearch =>
    Number.isInteger(Number(raw.v)) && Number(raw.v) > 0 ? { v: Number(raw.v) } : {},
  remountDeps: ({ params }) => params.artifact_id,
  component: ArtifactAskRoute,
})

function ArtifactAskRoute() {
  const { artifact_id } = Route.useParams()
  const { v } = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const page = useArtifactAskPage(
    api,
    artifact_id,
    v,
    brandNames(bootstrap.instance).short,
    bootstrap.instance.name,
  )
  return <DetailPage<ArtifactAskContext> {...page} />
}
