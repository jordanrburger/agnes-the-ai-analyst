import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { CommentRules } from './CommentRules'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi } from './api'
import { LinkReach } from './LinkReach'
import { PeopleGrants } from './PeopleGrants'

export interface AccessExtrasProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
}

export function AccessExtras({ client, artifact, brand, publicLinks }: AccessExtrasProps) {
  const state = useQuery({
    queryKey: KEYS.share(artifact.id),
    queryFn: () => client.shareState(artifact.id),
  })
  return (
    <div className="tw:flex tw:flex-col tw:text-sm" style={{ gap: 20, marginTop: 16 }}>
      {state.data ? (
        <PeopleGrants client={client} artifactId={artifact.id} state={state.data} />
      ) : (
        <StateView state="loading" message="Loading people…" />
      )}
      <LinkReach client={client} artifact={artifact} brand={brand} publicLinks={publicLinks} />
      <CommentRules client={client} artifact={artifact} />
    </div>
  )
}
