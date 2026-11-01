import { useQuery } from '@tanstack/react-query'
import { AppLink, Note, StateView } from '../../patterns'
import { byUrgency, type NoteItem } from '../../patterns/Note'
import type { ArtifactDetailApi } from './api'
import { collectionManageHref, collectionReaderHref } from './model'

export function CollectionContext({
  client,
  artifactId,
  collectionShareId,
  collectionPath,
  isCollection,
  readerUrl,
  notes = [],
}: {
  client: ArtifactDetailApi
  artifactId: string
  collectionShareId?: string
  collectionPath: string[]
  isCollection: boolean
  readerUrl?: string | null
  notes?: NoteItem[]
}) {
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collections'],
    queryFn: () => client.collections(artifactId),
  })
  const selected = parents.data?.data.find(
    (parent) =>
      Boolean(collectionShareId) &&
      (parent.share_id === collectionShareId || parent.id === collectionShareId),
  )
  const available = parents.data?.data ?? []
  if (
    !isCollection &&
    !parents.isPending &&
    !parents.error &&
    available.length === 0 &&
    !parents.data?.partial
  )
    return notes.length ? <Note items={byUrgency(notes)} /> : null
  const navigation = (
    <span className="tw:flex tw:flex-col tw:gap-2">
      {isCollection && (
        <span>
          <strong>Collection homepage</strong>
          {readerUrl && (
            <>
              {' '}
              ·{' '}
              <AppLink
                href={
                  collectionReaderHref(readerUrl, readerUrl, collectionShareId, collectionPath) ??
                  readerUrl
                }
              >
                Open collection
              </AppLink>
            </>
          )}
          {' · '}
          <AppLink href="#pd-collection">Manage collection</AppLink>
        </span>
      )}
      {parents.error && (
        <span>
          Could not load collections.{' '}
          <AppLink href="#pd-collection">Retry in collection settings</AppLink>
        </span>
      )}
      {available.map((parent) => (
        <span key={parent.id}>
          {selected?.id === parent.id ? 'From collection: ' : 'In collection: '}
          <strong>{parent.title}</strong>
          {parent.url && (
            <>
              {' '}
              ·{' '}
              <AppLink
                href={
                  selected?.id === parent.id
                    ? (collectionReaderHref(
                        parent.url,
                        readerUrl,
                        collectionPath.at(-2),
                        collectionPath.slice(0, -1),
                      ) ?? parent.url)
                    : parent.url
                }
              >
                Open collection
              </AppLink>
            </>
          )}
          {' · '}
          <AppLink
            href={collectionManageHref(
              parent.id,
              selected?.id === parent.id ? collectionPath.at(-2) : undefined,
              selected?.id === parent.id ? collectionPath.slice(0, -1) : undefined,
            )}
          >
            Manage collection
          </AppLink>
        </span>
      ))}
      {parents.data?.partial && <span>Some collections are unavailable to you.</span>}
    </span>
  )
  const items: NoteItem[] = [
    ...notes,
    ...(isCollection || !parents.isPending
      ? [{ id: 'artifact-collection-context', tone: 'neutral' as const, title: navigation }]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {items.length > 0 && <Note items={byUrgency(items)} />}
      {parents.isPending && <StateView state="loading" message="Loading collection context" />}
    </div>
  )
}
