import { useQuery } from '@tanstack/react-query'
import { AppLink } from '../../patterns'
import type { ArtifactDetailApi } from './api'

export function CollectionContext({
  client,
  artifactId,
  collectionShareId,
  isCollection,
  readerUrl,
}: {
  client: ArtifactDetailApi
  artifactId: string
  collectionShareId?: string
  isCollection: boolean
  readerUrl?: string | null
}) {
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collections'],
    queryFn: () => client.collections(artifactId),
  })
  const selected = parents.data?.data.find((parent) => Boolean(collectionShareId) && (parent.share_id === collectionShareId || parent.id === collectionShareId))
  const available = parents.data?.data ?? []
  return (
    <span className="tw:mt-2 tw:flex tw:flex-col tw:gap-2">
      {isCollection && (
        <span>
          <strong>Collection homepage</strong>
          {readerUrl && <> · <AppLink href={readerUrl}>Open collection</AppLink></>}
          {' · '}<AppLink href="#pd-collection">Manage collection</AppLink>
        </span>
      )}
      {parents.isPending && <span>Loading collection context…</span>}
      {parents.error && (
        <span>Could not load collections. <AppLink href="#pd-collection">Retry in collection settings</AppLink></span>
      )}
      {available.map((parent) => (
        <span key={parent.id}>
          {selected?.id === parent.id ? 'From collection: ' : 'In collection: '}
          <strong>{parent.title}</strong>
          {parent.url && <> · <AppLink href={parent.url}>Open collection</AppLink></>}
          {' · '}<AppLink href={`/artifacts/${encodeURIComponent(parent.id)}`}>Manage collection</AppLink>
        </span>
      ))}
      {parents.data?.partial && <span>Some collections are unavailable to you.</span>}
    </span>
  )
}
